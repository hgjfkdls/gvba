# {nombre del proyecto}

Proyecto administrado con [GVBA](https://github.com/hgjfkdls/gvba).

> Este archivo es la plantilla de referencia (`templates/project/`).
> La copia que `gvba create-project` escribe por defecto vive en
> `src/gvba/application/project_ops.py` (`_readme_template`); edítela allí
> si desea cambiar el texto por defecto de los nuevos proyectos.

## Uso

```powershell
gvba status --project .
gvba diff --project .
gvba pull --dry-run --project .
gvba pull --project .
gvba push --dry-run --project .
gvba push --project .
```

## Estructura

- `src/` — código VBA administrado (`modules/`, `classes/`, `forms/`, `documents/`).
- `backups/` — respaldos operacionales (`operations/`) y futuras versiones (`versions/`).
- `logs/` — logs de ejecución (no editar).
- `scripts/` — automatizaciones propias; **nunca** se ejecutan automáticamente.
- `.gvba/` — estado interno, journals, staging y locks (no editar a mano).
- `config.gvba.json` — contrato declarativo de configuración.

`.gvba/state.json` se versiona: la base común debe viajar con el repositorio
para que la comparación de tres vías funcione entre clonaciones.
