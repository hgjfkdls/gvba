"""Códigos de salida estables de GVBA (§23.2).

El contrato fino para agentes son los códigos ``W_...``/``E_...`` del envelope
JSON; los códigos de salida son la señal gruesa. El orden de evaluación
normativo es: 2 → 12 → 10 → 3 → 11 → 4 → 7 → 8 → 9 → 6 → 5 → 0, con 1 como
fallback cuando ninguna regla anterior encaja.
"""

from __future__ import annotations

SUCCESS = 0
INTERNAL_ERROR = 1
INVALID_USAGE = 2
INVALID_CONFIG = 3
OPERATIONAL_PRECONDITION = 4
DIFFERENCES = 5
CONFLICT = 6
DOCUMENT_LOCKED = 7
VBA_ACCESS_DENIED = 8
BACKUP_STAGING_FAILURE = 9
RECOVERY_REQUIRED = 10
SCHEMA_INCOMPATIBLE = 11
LOCK_ACTIVE = 12

#: Orden de evaluación normativo (§23.2): se emite el primero que aplique.
EVALUATION_ORDER: tuple[int, ...] = (2, 12, 10, 3, 11, 4, 7, 8, 9, 6, 5, 0)

MEANINGS: dict[int, str] = {
    SUCCESS: "Éxito; incluye no-op seguro",
    INTERNAL_ERROR: "Error inesperado interno",
    INVALID_USAGE: "Uso inválido de CLI",
    INVALID_CONFIG: "Configuración/estructura inválida",
    OPERATIONAL_PRECONDITION: "Precondición operacional no cumplida",
    DIFFERENCES: "Diferencias encontradas por diff sin conflicto",
    CONFLICT: "Conflicto o estado bloqueante",
    DOCUMENT_LOCKED: "Documento bloqueado, abierto o de solo lectura",
    VBA_ACCESS_DENIED: "Acceso a VBA denegado o proyecto protegido",
    BACKUP_STAGING_FAILURE: "Fallo de backup/staging/verificación antes de commit",
    RECOVERY_REQUIRED: "Recuperación requerida o resultado de commit incierto",
    SCHEMA_INCOMPATIBLE: "Esquema/versión incompatible",
    LOCK_ACTIVE: "Operación concurrente/lock activo",
}


def resolve(*codes: int) -> int:
    """Resuelve el código de salida entre los códigos aplicables.

    Se emite el primero en el orden de evaluación normativo. Si ningún código
    pertenece al orden pero está ``INTERNAL_ERROR``, se emite 1; en otro caso 0.
    """
    present = {c for c in codes if c is not None}
    ordered = [c for c in EVALUATION_ORDER if c in present]
    if ordered:
        return ordered[0]
    if INTERNAL_ERROR in present:
        return INTERNAL_ERROR
    return SUCCESS
