"""Adaptador VBIDE genérico sobre COM/pywin32 (§9, §16, §17, §20.5).

Comparte toda la lógica entre Excel y Word; las diferencias de host (parámetros
de apertura/cierre, identificadores de programa) viven en los hooks de cada
subclase. La regla de dominio se respeta: los tipos COM solo aparecen aquí.

Round-trip de representación:

- **Lectura (inventario):** se usa ``VBComponent.Export`` para todos los tipos
  (módulos, clases, formularios y módulos de documento), de modo que el texto
  observado en Office es exactamente el que ``pull`` escribiría en ``src/`` y
  los hashes coinciden con los artefactos ya sincronizados.
- **Escritura (push):** módulos/clases/formularios se importan desde un
  temporal; los módulos de documento reemplazan su ``CodeModule`` preservando
  el objeto y su ``CodeName`` (§9.4), strippando el bloque de atributos.
- El código se decodifica/codifica con el código de página del sistema en la
  frontera COM (VBIDE usa ANSI), manteniendo UTF-8 dentro de ``src/`` (§10.2).
"""

from __future__ import annotations

import locale
import logging
import shutil
import tempfile
from contextlib import contextmanager
from pathlib import Path
from typing import Iterator

from gvba.domain.canonical import (
    hash_document_module,
    hash_form,
    hash_text,
)
from gvba.domain.components import (
    Application,
    ComponentIdentity,
    ComponentKind,
    OfficeComponent,
    OfficeInventory,
    ReferenceInfo,
)
from gvba.infrastructure import fs
from gvba.infrastructure.office import com_utils
from gvba.infrastructure.office.base import (
    ApplyResult,
    ComponentOperation,
    DocumentInaccessible,
    DocumentState,
    OfficeError,
    VerificationFailed,
    VbaAccessDenied,
)
from gvba.infrastructure.office.signature import detect_signature

_LOG = logging.getLogger(__name__)

_KIND_BY_VBEXT = {
    com_utils.VBEXT_CT_STANDARD_MODULE: ComponentKind.STANDARD_MODULE,
    com_utils.VBEXT_CT_CLASS_MODULE: ComponentKind.CLASS_MODULE,
    com_utils.VBEXT_CT_MSFORM: ComponentKind.USER_FORM,
    com_utils.VBEXT_CT_DOCUMENT_MODULE: ComponentKind.DOCUMENT_MODULE,
}

#: HRESULT que indican que el VBE no está disponible en la instancia (§30):
#: el VBE (y por tanto ``VBComponent.Export``/``Import``) requiere haber
#: inicializado la ventana de Excel en algunos entornos. Ver detalle de
#: diagnóstico en ``docs/11-solucion-de-problemas.md``.
_VBE_UNAVAILABLE_HRESULTS = frozenset(
    {
        0x800A03EC,  # error genérico de Excel (VBE no inicializado)
        0x800AC372,  # operación VBE rechazada
    }
)

#: "Excel ocupado": la llamada fue rechazada porque el hilo principal está
#: procesando algo (activación, carga de paneles...). Se reintenta en sitio
#: con backoff; no requiere recrear la sesión.
_BUSY_HRESULT = 0x80010001  # RPC_E_CALL_REJECTED


def _hresult_of(exc: BaseException) -> int | None:
    """Extrae el HRESULT de un ``com_error`` (argumento o interno)."""
    try:
        hresult = exc.args[0]
        if isinstance(hresult, int):
            value = hresult & 0xFFFFFFFF
            if value in _VBE_UNAVAILABLE_HRESULTS or value == _BUSY_HRESULT:
                return value
        info = exc.args[2] if len(exc.args) > 2 else None
        if isinstance(info, (tuple, list)) and len(info) >= 6:
            inner = info[5]
            if isinstance(inner, int):
                value = inner & 0xFFFFFFFF
                if value in _VBE_UNAVAILABLE_HRESULTS or value == _BUSY_HRESULT:
                    return value
    except (AttributeError, IndexError, TypeError):
        return None
    return None


def _vbe_unavailable(exc: BaseException) -> bool:
    """¿El fallo corresponde a "VBE no disponible en instancia oculta"?"""
    return _hresult_of(exc) in _VBE_UNAVAILABLE_HRESULTS


def _is_busy(exc: BaseException) -> bool:
    """¿El fallo es un rechazo transitorio (Excel ocupado)?"""
    return _hresult_of(exc) == _BUSY_HRESULT


def retry_if_busy(fn, *, attempts: int = 6, base_delay: float = 0.5):
    """Reintenta ``fn`` solo ante ``RPC_E_CALL_REJECTED`` con backoff.

    Excel rechaza llamadas mientras su hilo principal procesa (activación,
    carga de paneles...). En cada espera se intenta cerrar el Asistente de
    activación de la propia instancia si estuviera visible. Espera acumulada
    máxima ≈ 7,5 s. Otros errores se propagan tal cual.
    """
    import time

    for attempt in range(attempts):
        try:
            return fn()
        except Exception as exc:
            if not _is_busy(exc) or attempt == attempts - 1:
                raise
            com_utils.dismiss_activation_dialog()
            time.sleep(base_delay * (attempt + 1))


def _system_encoding() -> str:
    return locale.getpreferredencoding(False) or "cp1252"


def decode_office_text(raw: bytes) -> str:
    """Decodifica texto exportado por VBIDE (ANSI del sistema) → Unicode."""
    for encoding in ("utf-8-sig", _system_encoding(), "cp1252"):
        try:
            return raw.decode(encoding)
        except (UnicodeDecodeError, LookupError):
            continue
    return raw.decode("utf-8", errors="replace")


def encode_for_office(text: str) -> bytes:
    """Codifica texto Unicode → código de página de Office para importar.

    Un carácter no representable es error de artefacto (nunca corrupción
    silenciosa, §20.1.1).
    """
    try:
        return text.encode(_system_encoding())
    except UnicodeEncodeError as exc:
        raise OfficeError(
            f"el carácter U+{exc.object[exc.start]:04X} no es representable en "
            f"el código de página de Office ({_system_encoding()}); corrija el "
            "artefacto antes de hacer push",
            code="E_INVALID_ARTIFACT",
        ) from exc


def code_from_exported(text: str) -> str:
    """Extrae el código real de una exportación (tras el último ``Attribute``).

    Los módulos de documento se reemplazan vía ``CodeModule``, que no admite el
    bloque ``VERSION/Attribute`` de la exportación.
    """
    normalized = text.replace("\r\n", "\n").replace("\r", "\n")
    lines = normalized.split("\n")
    last_attr = -1
    for index, line in enumerate(lines):
        if line.startswith("Attribute "):
            last_attr = index
    if last_attr < 0:
        return normalized
    rest = lines[last_attr + 1 :]
    while rest and rest[0].strip() == "":
        rest.pop(0)
    return "\n".join(rest)


class VbideAdapterBase:
    """Implementación ``OfficeAdapter`` sobre VBIDE/COM (§6.3)."""

    PROG_ID: str = ""
    APPLICATION: Application = Application.EXCEL

    def __init__(self) -> None:
        self._apps: list[object] = []
        self._app: object | None = None  # instancia de la sesión activa
        self._vbe_fallback_used = False
        #: Cuando el VBE no responde en instancia oculta, la próxima sesión
        #: nace con la ventana visible (diagnóstico spike §30).
        self._force_visible = False

    # -- hooks de host ------------------------------------------------------
    def _open_app(self):
        app = com_utils.dispatch_ex(self.PROG_ID)
        com_utils.configure_app(app, application=self.APPLICATION.value)
        if self._force_visible:
            # Fallback VBE: en este entorno el VBE no arranca en instancias
            # ocultas (§30); la sesión reintenta ya visible.
            try:
                app.Visible = True
            except Exception:
                pass
        # PID de NUESTRA instancia: permite operar solo sobre ventanas propias
        # (cierre del Asistente de activación, §20.5).
        com_utils.set_session_pid(com_utils.pid_of(app))
        self._apps.append(app)
        return app

    def _open_document(self, app, path: Path, *, readonly: bool):
        raise NotImplementedError

    def _close_document(self, doc, *, save: bool) -> None:
        raise NotImplementedError

    def _quit(self, app) -> None:
        try:
            app.Quit()
        except Exception:
            pass

    # -- sesión -------------------------------------------------------------
    @contextmanager
    def _opened(
        self, path: Path, *, readonly: bool, save: bool = False
    ) -> Iterator[tuple[object, object]]:
        """Abre app + documento con macros deshabilitadas y libera al salir (§20.5)."""
        with com_utils.com_sta():
            app = self._open_app()
            self._app = app
            self._vbe_fallback_used = False
            try:
                try:
                    doc = self._open_document(app, path, readonly=readonly)
                except (OfficeError, VbaAccessDenied, DocumentInaccessible):
                    raise
                except Exception as exc:
                    # Un rechazo transitorio del VBE se propaga tal cual para
                    # que el wrapper de sesión reintente con instancia visible.
                    if _vbe_unavailable(exc):
                        raise
                    mapped = com_utils.translate_com_error(exc, document=path)
                    if mapped is not None:
                        raise mapped from exc
                    raise OfficeError(
                        f"no se pudo abrir {path}: {exc}",
                        code="E_DOCUMENT_LOCKED",
                    ) from exc
                try:
                    yield app, doc
                finally:
                    try:
                        self._close_document(doc, save=save and not readonly)
                    except Exception as exc:
                        # No se enmascara el resultado (``verify()`` detecta la
                        # divergencia), pero la causa queda registrada.
                        _LOG.warning("no se pudo cerrar el documento: %s", exc)
                    doc = None  # wrapper liberado antes de salir del STA
            finally:
                self._quit(app)
                if app in self._apps:
                    self._apps.remove(app)
                # Sin referencias vivas antes de CoUninitialize (§20.5): se
                # desreferencia primero y solo después se recolecta.
                self._app = None
                app = None
                com_utils.release()
                com_utils.set_session_pid(None)

    def _run_with_vbe_fallback(self, fn):
        """Ejecuta una operación completa de sesión con reintento VBE.

        En algunos entornos el VBE no se inicializa en instancias ocultas
        (``Visible=False``): ``Export``/``Import``/``VBProject`` fallan con
        un HRESULT de la lista ``_VBE_UNAVAILABLE_HRESULTS`` (o rechazo
        transitorio ``RPC_E_CALL_REJECTED``). En ese caso se marca la
        próxima sesión para que **nazca visible** y se reintenta con backoff
        (hasta 5 intentos). Diagnóstico del spike §30; detalle en
        ``docs/11-solucion-de-problemas.md``.
        """
        import time

        attempts = 0
        while True:
            try:
                return fn()
            except Exception as exc:
                attempts += 1
                if attempts > 5 or not _vbe_unavailable(exc):
                    raise
                self._force_visible = True
                self._vbe_fallback_used = True
                time.sleep(0.3 * attempts)  # da tiempo a Excel a procesar

    # -- OfficeAdapter ------------------------------------------------------
    def check_office(self) -> None:
        """Comprueba que Office esté instalado y automatizable (§8.5)."""
        with com_utils.com_sta():
            app = self._open_app()
            try:
                self._quit(app)
            finally:
                if app in self._apps:
                    self._apps.remove(app)
                # Sin referencias vivas antes de CoUninitialize (§20.5):
                # una instancia desconectada provocaría 0x80010108.
                app = None
                com_utils.release()

    def probe_document(self, document: Path) -> DocumentState:
        """Estado del documento sin abrirlo para modificar (§16.1)."""
        if not document.exists():
            return DocumentState(exists=False, detail="el documento no existe")
        locked = com_utils.file_is_locked(document)
        readonly = com_utils.file_is_readonly(document)
        return DocumentState(
            exists=True,
            is_open=locked,
            readonly=readonly,
            locked=locked,
            signature_detected=detect_signature(document),
            vba_protected=False,
            vba_access=True,
        )

    def check_vba_access(self, document: Path) -> None:
        """Comprueba acceso programático a VBProject y proyecto no protegido."""
        self._run_with_vbe_fallback(
            lambda: self._check_vba_access_once(document)
        )

    def _check_vba_access_once(self, document: Path) -> None:
        with self._opened(document, readonly=True) as (_app, doc):
            self._vbproject(doc, document=document)

    def read_inventory(self, document: Path) -> OfficeInventory:
        """Inventario en modo controlado y solo lectura lógica (§15, paso 7)."""
        probe = self.probe_document(document)
        if not probe.exists:
            raise OfficeError(
                f"el documento {document} no existe", code="E_DOCUMENT_MISSING"
            )
        fingerprint = fs.hash_file(document) if document.exists() else None
        signature = probe.signature_detected or detect_signature(document)

        protected, components, references = self._run_with_vbe_fallback(
            lambda: self._read_session(document)
        )

        return OfficeInventory(
            components=components,
            references=references,
            document_fingerprint=fingerprint,
            signature_detected=signature,
            protected=protected,
            document_open=probe.is_open,
            document_readonly=probe.readonly,
        )

    def _read_session(self, document: Path):
        """Sesión de lectura completa (app + documento + VBE) — reintenable."""
        with self._opened(document, readonly=True) as (_app, doc):
            vb = self._vbproject(doc, document=document)
            protected = bool(self._safe(lambda: vb.Protection, False))
            components = self._read_components(vb, document)
            references = self._read_references(vb)
        return protected, components, references

    def apply_plan(
        self, staged_document: Path, operations: list[ComponentOperation]
    ) -> ApplyResult:
        """Aplica el plan sobre la copia en staging (§16.2, pasos 8-10)."""
        result = ApplyResult()
        if not operations:
            return result
        applied = self._run_with_vbe_fallback(
            lambda: self._apply_session(staged_document, operations)
        )
        result.applied.extend(applied)
        return result

    def _apply_session(
        self, staged_document: Path, operations: list[ComponentOperation]
    ) -> list[str]:
        """Sesión de aplicación completa (app + documento + VBE) — reintenable.

        Reintentar es seguro: cada acción es idempotente (quitar+importar,
        borrar si existe, reemplazar código de documento).
        """
        with self._opened(staged_document, readonly=False, save=True) as (_app, doc):
            vb = self._vbproject(doc, document=staged_document)
            temp_dir = Path(tempfile.mkdtemp(prefix="gvba_"))
            try:
                applied: list[str] = []
                for op in operations:
                    self._apply_one(vb, op, temp_dir, staged_document)
                    applied.append(op.component_id)
                return applied
            finally:
                shutil.rmtree(temp_dir, ignore_errors=True)

    def verify(self, document: Path, expected: dict[str, str | None]) -> None:
        """Reabre y verifica identidades y hashes esperados (§16.2, pasos 12/15).

        Un valor ``None`` en ``expected`` exige que el componente NO exista
        (borrado confirmado).
        """
        inventory = self.read_inventory(document)
        actual: dict[str, str] = {}
        for comp in inventory.components:
            cid = comp.identity.component_id
            digest = self._hash_component(comp)
            if digest is not None:
                actual[cid] = digest
        for cid, expected_hash in expected.items():
            if expected_hash is None:
                if cid in actual:
                    raise VerificationFailed(
                        f"el componente {cid} debía haberse eliminado"
                    )
                continue
            if cid not in actual:
                raise VerificationFailed(
                    f"componente ausente tras el commit: {cid}"
                )
            if actual[cid] != expected_hash:
                raise VerificationFailed(
                    f"hash verificado distinto del esperado para {cid}"
                )

    def close(self) -> None:
        """Libera todas las instancias creadas por la herramienta (§20.5)."""
        for app in list(reversed(self._apps)):
            try:
                app.Quit()
            except Exception:
                pass
        self._apps.clear()
        com_utils.release()

    # -- internals ----------------------------------------------------------
    @staticmethod
    def _safe(fn, default):
        try:
            return fn()
        except Exception:
            return default

    def _vbproject(self, doc, *, document: Path | None = None):
        try:
            # El primer acceso puede ser rechazado si Excel está ocupado:
            # reintento en sitio con backoff (retry_if_busy).
            vb = retry_if_busy(lambda: doc.VBProject)
            retry_if_busy(lambda: vb.Name)  # fuerza el acceso programático
            return vb
        except Exception as exc:
            # Un rechazo transitorio del VBE (RPC/VBE no inicializado) se
            # propaga tal cual para que el wrapper reintente con ventana
            # visible (_run_with_vbe_fallback); solo los errores reales de
            # confianza/protección se traducen.
            if _vbe_unavailable(exc):
                raise
            mapped = com_utils.translate_com_error(exc, document=document)
            if mapped is not None:
                raise mapped from exc
            raise VbaAccessDenied(
                f"no se pudo acceder al modelo VBA: {exc}", protected=False
            ) from exc

    def _read_references(self, vb) -> list[ReferenceInfo]:
        """Inventario de referencias en solo lectura (§9.6)."""
        refs: list[ReferenceInfo] = []
        try:
            collection = vb.References
            count = retry_if_busy(lambda: int(collection.Count))
        except Exception:
            return refs
        for index in range(1, count + 1):
            try:
                ref = retry_if_busy(lambda: collection.Item(index))
                name = str(self._safe(lambda: ref.Name, ""))
                guid = str(self._safe(lambda: ref.GUID, "") or "") or None
                major = self._safe(lambda: ref.Major, None)
                minor = self._safe(lambda: ref.Minor, None)
                version = (
                    f"{major}.{minor}" if major is not None and minor is not None else None
                )
                broken = bool(self._safe(lambda: ref.IsBroken, False))
                full_path = self._safe(lambda: ref.FullPath, "")
                resolved = bool(full_path) and not broken
                refs.append(
                    ReferenceInfo(
                        name=name,
                        guid=guid,
                        version=version,
                        resolved=resolved,
                        broken=broken,
                    )
                )
            except Exception:
                continue
        return refs

    def _read_components(self, vb, document: Path) -> list[OfficeComponent]:
        components: list[OfficeComponent] = []
        try:
            count = retry_if_busy(lambda: int(vb.VBComponents.Count))
        except Exception as exc:
            if _vbe_unavailable(exc):
                raise  # reintento con ventana visible (wrapper VBE)
            mapped = com_utils.translate_com_error(exc, document=document)
            if mapped is not None:
                raise mapped from exc
            raise VbaAccessDenied(
                f"no se pudo inventariar VBComponents: {exc}"
            ) from exc
        for index in range(1, count + 1):
            comp = retry_if_busy(lambda: vb.VBComponents.Item(index))
            component = self._read_component(comp)
            if component is not None:
                components.append(component)
        return components

    def _read_component(self, comp) -> OfficeComponent | None:
        try:
            ctype = int(comp.Type)
        except Exception:
            return None
        kind = _KIND_BY_VBEXT.get(ctype)
        if kind is None:
            return None
        try:
            name = str(comp.Name)
        except Exception:
            return None
        identity = ComponentIdentity(
            application=self.APPLICATION,
            kind=kind,
            internal_name=name,
            office_object_id=name if kind is ComponentKind.DOCUMENT_MODULE else None,
        )
        text, frx = self._export_component(comp, kind, name)
        return OfficeComponent(identity=identity, text=text, frx_bytes=frx)

    def _export_component(
        self, comp, kind: ComponentKind, name: str
    ) -> tuple[str | None, bytes | None]:
        """Exporta a un temporal y lee la representación canónica (§9).

        ``VBComponent.Export`` REQUIERE una ruta de **archivo** explícita en
        esta versión de Office: pasar un directorio falla con 0x800AC372
        (diagnóstico del spike §30 en ``docs/11-solucion-de-problemas.md``).
        """
        temp_dir = Path(tempfile.mkdtemp(prefix="gvba_exp_"))
        try:
            target = temp_dir / f"component{kind.extension}"
            try:
                retry_if_busy(lambda: comp.Export(str(target)))
            except Exception:
                # Fallback: módulo de documento vía CodeModule (§9.4).
                if kind is not ComponentKind.DOCUMENT_MODULE:
                    raise
                return self._code_module_text(comp), None
            if not target.exists():
                return None, None
            text = decode_office_text(fs.win_long(target).read_bytes())
            if kind is ComponentKind.USER_FORM:
                frx = target.with_suffix(".frx")
                frx_bytes = (
                    fs.win_long(frx).read_bytes() if frx.exists() else None
                )
                return text, frx_bytes
            return text, None
        finally:
            shutil.rmtree(temp_dir, ignore_errors=True)

    @staticmethod
    def _code_module_text(comp) -> str | None:
        try:
            module = comp.CodeModule
            line_count = int(module.CountOfLines)
            if line_count <= 0:
                return ""
            raw = str(module.Lines(1, line_count))
            return raw
        except Exception:
            return None

    @staticmethod
    def _hash_component(component: OfficeComponent) -> str | None:
        identity = component.identity
        if component.text is None:
            return None
        if identity.kind is ComponentKind.USER_FORM:
            return hash_form(component.text, component.frx_bytes)
        if identity.kind is ComponentKind.DOCUMENT_MODULE:
            return hash_document_module(identity, component.text)
        return hash_text(component.text)

    # -- aplicación del plan ------------------------------------------------
    def _apply_one(
        self, vb, op: ComponentOperation, temp_dir: Path, document: Path
    ) -> None:
        existing = self._find(vb, op.identity)
        if op.action == "delete":
            if existing is not None:
                if op.identity.kind is ComponentKind.DOCUMENT_MODULE:
                    raise OfficeError(
                        "los módulos de documento nunca se eliminan (§12.6)",
                        code="E_INVALID_ARTIFACT",
                    )
                vb.VBComponents.Remove(existing)
            return

        if op.identity.kind is ComponentKind.DOCUMENT_MODULE:
            self._replace_document_module(existing, op, document)
            return

        # create / update / restore: quitar (si existe) e importar desde temporal.
        if existing is not None:
            retry_if_busy(lambda: vb.VBComponents.Remove(existing))
        temp_path = self._write_temp(op, temp_dir)
        try:
            retry_if_busy(lambda: vb.VBComponents.Import(str(temp_path)))
        except Exception as exc:
            mapped = com_utils.translate_com_error(exc, document=document)
            if mapped is not None:
                raise mapped from exc
            raise OfficeError(
                f"falló la importación de {op.identity.internal_name}: {exc}",
                code="E_STAGING_FAILED",
            ) from exc

    @staticmethod
    def _find(vb, identity: ComponentIdentity):
        try:
            count = int(vb.VBComponents.Count)
        except Exception:
            return None
        expected_type = {
            ComponentKind.STANDARD_MODULE: com_utils.VBEXT_CT_STANDARD_MODULE,
            ComponentKind.CLASS_MODULE: com_utils.VBEXT_CT_CLASS_MODULE,
            ComponentKind.USER_FORM: com_utils.VBEXT_CT_MSFORM,
            ComponentKind.DOCUMENT_MODULE: com_utils.VBEXT_CT_DOCUMENT_MODULE,
        }[identity.kind]
        for index in range(1, count + 1):
            comp = vb.VBComponents.Item(index)
            try:
                if (
                    str(comp.Name) == identity.internal_name
                    and int(comp.Type) == expected_type
                ):
                    return comp
            except Exception:
                continue
        return None

    @staticmethod
    def _write_temp(op: ComponentOperation, temp_dir: Path) -> Path:
        ext = op.identity.kind.extension
        path = temp_dir / f"{op.identity.internal_name}{ext}"
        payload = encode_for_office(op.text or "")
        fs.atomic_write_bytes(path, payload)
        if op.identity.kind is ComponentKind.USER_FORM and op.frx_bytes is not None:
            fs.atomic_write_bytes(path.with_suffix(".frx"), op.frx_bytes)
        return path

    @staticmethod
    def _replace_document_module(existing, op: ComponentOperation, document: Path) -> None:
        """Reemplaza el código preservando objeto y ``CodeName`` (§9.4)."""
        if existing is None:
            raise OfficeError(
                f"el módulo de documento {op.identity.internal_name} ya no "
                "existe en el documento (error de identidad, §9.4)",
                code="E_IDENTITY_ERROR",
            )
        try:
            module = existing.CodeModule
            line_count = retry_if_busy(lambda: int(module.CountOfLines))
            if line_count > 0:
                retry_if_busy(lambda: module.DeleteLines(1, line_count))
            code = code_from_exported(op.text or "")
            if code:
                payload = code.replace("\r\n", "\n").replace("\n", "\r\n")
                retry_if_busy(lambda: module.AddFromString(payload))
        except Exception as exc:
            mapped = com_utils.translate_com_error(exc, document=document)
            if mapped is not None:
                raise mapped from exc
            raise OfficeError(
                f"no se pudo reemplazar el código de "
                f"{op.identity.internal_name}: {exc}",
                code="E_STAGING_FAILED",
            ) from exc
