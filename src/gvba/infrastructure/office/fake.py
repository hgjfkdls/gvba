"""Adaptador Office fake en memoria (NFR-007).

Permite probar la máquina de estados, planificación y transacciones sin
Office (§26.1, niveles 1-3 y 6). Registra documentos en un diccionario por
ruta y simula altas, modificaciones, eliminaciones y fallos inyectables.
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass, field
from pathlib import Path

from gvba.domain.canonical import (
    hash_document_module,
    hash_form,
    hash_text,
)
from gvba.domain.components import (
    ComponentKind,
    OfficeComponent,
    OfficeInventory,
    ReferenceInfo,
)
from gvba.infrastructure.office.base import (
    ApplyResult,
    ComponentOperation,
    DocumentState,
    VerificationFailed,
)


@dataclass
class _FakeDoc:
    components: dict[str, OfficeComponent] = field(default_factory=dict)
    signature: bool = False
    protected: bool = False
    is_open: bool = False
    readonly: bool = False
    exists: bool = True
    references: list[ReferenceInfo] = field(default_factory=list)
    #: Contador para simular cambios externos al documento.
    revision: int = 0


class FakeOfficeAdapter:
    """Implementación ``OfficeAdapter`` en memoria con fallos inyectables."""

    def __init__(self) -> None:
        self.docs: dict[str, _FakeDoc] = {}
        self.calls: list[str] = []
        #: eventos que deben fallar: {"read_inventory": OfficeError, ...}
        self.fail_on: dict[str, Exception] = {}
        self.apply_log: list[tuple[str, str, str]] = []

    # -- registro de documentos ---------------------------------------------
    def register_document(
        self,
        document: Path | str,
        components: list[OfficeComponent] | None = None,
        *,
        signature: bool = False,
        protected: bool = False,
        is_open: bool = False,
        readonly: bool = False,
        exists: bool = True,
        references: list[ReferenceInfo] | None = None,
    ) -> None:
        key = str(Path(document))
        doc = _FakeDoc(
            signature=signature,
            protected=protected,
            is_open=is_open,
            readonly=readonly,
            exists=exists,
            references=list(references or []),
        )
        for comp in components or []:
            doc.components[comp.identity.component_id] = comp
        self.docs[key] = doc

    def _get(self, document: Path) -> _FakeDoc:
        key = str(Path(document))
        if key not in self.docs or not self.docs[key].exists:
            self.docs[key] = _FakeDoc(exists=False)
        return self.docs[key]

    def touch(self, document: Path | str) -> None:
        """Simula una modificación externa del documento (cambia el fingerprint)."""
        self._get(Path(document)).revision += 1

    # -- OfficeAdapter -------------------------------------------------------
    def check_office(self) -> None:
        self.calls.append("check_office")
        exc = self.fail_on.get("check_office")
        if exc:
            raise exc

    def check_vba_access(self, document: Path) -> None:
        self.calls.append(f"check_vba_access:{document}")
        exc = self.fail_on.get("check_vba_access")
        if exc:
            raise exc
        doc = self._get(document)
        if doc.protected:
            from gvba.infrastructure.office.base import VbaAccessDenied

            raise VbaAccessDenied(
                "proyecto VBA protegido: acceso al código denegado", protected=True
            )

    def probe_document(self, document: Path) -> DocumentState:
        self.calls.append(f"probe_document:{document}")
        exc = self.fail_on.get("probe_document")
        if exc:
            raise exc
        doc = self._get(document)
        if not doc.exists:
            return DocumentState(exists=False, detail="el documento no existe")
        return DocumentState(
            exists=True,
            is_open=doc.is_open,
            readonly=doc.readonly,
            locked=False,
            signature_detected=doc.signature,
            vba_protected=doc.protected,
            vba_access=not doc.protected,
            detail="fake",
        )

    def read_inventory(self, document: Path) -> OfficeInventory:
        self.calls.append(f"read_inventory:{document}")
        exc = self.fail_on.get("read_inventory")
        if exc:
            raise exc
        doc = self._get(document)
        if not doc.exists:
            from gvba.infrastructure.office.base import OfficeError

            raise OfficeError(
                f"el documento {document} no existe", code="E_DOCUMENT_MISSING"
            )
        components = [OfficeComponent(
            identity=c.identity, text=c.text, frx_bytes=c.frx_bytes
        ) for c in doc.components.values()]
        return OfficeInventory(
            components=components,
            references=list(doc.references),
            document_fingerprint=self._fingerprint(doc),
            signature_detected=doc.signature,
            protected=doc.protected,
            document_open=doc.is_open,
            document_readonly=doc.readonly,
        )

    def apply_plan(
        self, staged_document: Path, operations: list[ComponentOperation]
    ) -> ApplyResult:
        self.calls.append(f"apply_plan:{staged_document}")
        exc = self.fail_on.get("apply_plan")
        if exc:
            raise exc
        key = str(staged_document)
        if key not in self.docs:
            # §16.2, paso 6: el staged es una copia byte a byte del original;
            # se clona el registro del documento original con el mismo nombre.
            self.docs[key] = self._clone_by_name(staged_document)
        doc = self.docs[key]
        doc.exists = True
        result = ApplyResult()
        for op in operations:
            self.apply_log.append((key, op.component_id, op.action))
            if op.action == "delete":
                doc.components.pop(op.component_id, None)
            else:
                doc.components[op.component_id] = OfficeComponent(
                    identity=op.identity, text=op.text, frx_bytes=op.frx_bytes
                )
            result.applied.append(op.component_id)
        doc.revision += 1
        return result

    def verify(self, document: Path, expected: dict[str, str | None]) -> None:
        self.calls.append(f"verify:{document}")
        exc = self.fail_on.get("verify")
        if exc:
            raise exc
        key = str(document)
        doc = self.docs.get(key)
        # §16.2, paso 14: cuando se verifica el original tras COMMITTING, el
        # reemplazo ya ocurrió — el contenido staged sustituye al original.
        if doc is None or not doc.exists or not self._matches(doc, expected):
            staged = self._find_staged(document)
            if staged is not None:
                self.docs[key] = staged
                doc = staged
        if doc is None or not doc.exists:
            raise VerificationFailed(f"el documento {document} no reabre")
        for cid, expected_hash in expected.items():
            comp = doc.components.get(cid)
            if expected_hash is None:
                if comp is not None:
                    raise VerificationFailed(
                        f"el componente {cid} debía haberse eliminado"
                    )
                continue
            if comp is None:
                raise VerificationFailed(
                    f"componente ausente tras el commit: {cid}"
                )
            actual = self._hash_component(comp)
            if actual != expected_hash:
                raise VerificationFailed(
                    f"hash verificado distinto del esperado para {cid}"
                )

    def close(self) -> None:
        self.calls.append("close")

    # -- utilidades ----------------------------------------------------------
    def _clone_by_name(self, path: Path) -> "_FakeDoc":
        name = Path(path).name.lower()
        for key, rec in self.docs.items():
            if key != str(path) and rec.exists and Path(key).name.lower() == name:
                clone = _FakeDoc(
                    signature=rec.signature,
                    protected=rec.protected,
                    exists=True,
                    references=list(rec.references),
                    revision=rec.revision,
                )
                clone.components = {
                    cid: OfficeComponent(
                        identity=c.identity, text=c.text, frx_bytes=c.frx_bytes
                    )
                    for cid, c in rec.components.items()
                }
                return clone
        return _FakeDoc(exists=True)

    def _find_staged(self, document: Path) -> "_FakeDoc | None":
        name = Path(document).name.lower()
        for key, rec in self.docs.items():
            if key == str(document):
                continue
            if rec.exists and Path(key).name.lower() == name:
                return rec
        return None

    def _matches(self, doc: "_FakeDoc | None", expected: dict[str, str | None]) -> bool:
        if doc is None or not doc.exists:
            return False
        for cid, digest in expected.items():
            comp = doc.components.get(cid)
            if digest is None:
                if comp is not None:
                    return False
                continue
            if comp is None or self._hash_component(comp) != digest:
                return False
        return True
    @staticmethod
    def _hash_component(comp: OfficeComponent) -> str | None:
        identity = comp.identity
        if comp.text is None:
            return None
        if identity.kind is ComponentKind.USER_FORM:
            return hash_form(comp.text, comp.frx_bytes)
        if identity.kind is ComponentKind.DOCUMENT_MODULE:
            return hash_document_module(identity, comp.text)
        return hash_text(comp.text)

    @staticmethod
    def _fingerprint(doc: _FakeDoc) -> str:
        payload = {
            "revision": doc.revision,
            "components": {
                cid: {"text": c.text, "frx": len(c.frx_bytes or b"")}
                for cid, c in sorted(doc.components.items())
            },
        }
        digest = hashlib.sha256(
            json.dumps(payload, sort_keys=True).encode("utf-8")
        ).hexdigest()
        return f"sha256:{digest}"
