# Manual de usuario — GVBA

Guía completa de uso de **GVBA**, la herramienta de línea de comandos que
moderniza el desarrollo de VBA: sincroniza, versiona y gestiona proyectos
VBA de Microsoft Office desde la terminal.

Este manual está pensado para leerse en orden si es la primera vez que usas la
herramienta; cada página también funciona como referencia independiente.

## Contenido

### Empezar

| Página | Contenido |
|---|---|
| [01. Instalación](01-instalacion.md) | Requisitos, instalación del ejecutable, build desde código, verificación |
| [02. Inicio rápido](02-inicio-rapido.md) | Tutorial de 5 minutos: crear proyecto, asociar documento y primera sincronización |

### Referencia

| Página | Contenido |
|---|---|
| [03. Conceptos](03-conceptos.md) | Base común, comparación de tres vías, identidad de componentes, estados, bootstrap |
| [04. Comandos](04-comandos.md) | Sintaxis, opciones y ejemplos de los 14 comandos |
| [05. Configuración](05-configuracion.md) | `config.gvba.json`, variables `${VAR}`, `.env`, reglas de rutas |
| [06. Automatización con JSON](06-automatizacion-json.md) | Envelope JSON, códigos de salida y códigos `W_*`/`E_*` para agentes |

### Operación diaria

| Página | Contenido |
|---|---|
| [07. Flujos de trabajo](07-flujos-de-trabajo.md) | Ciclo diario, trabajo en equipo con Git, modo offline, varios proyectos |
| [08. Conflictos](08-conflictos.md) | Todos los estados, qué bloquea y cómo resolver cada conflicto |
| [09. Respaldos y recuperación](09-respaldos-y-recuperacion.md) | Respaldos operacionales/manuales, retención y `gvba recover` |
| [10. Seguridad](10-seguridad.md) | Confianza en el modelo VBA, firmas, proyectos protegidos, locks |
| [11. Solución de problemas](11-solucion-de-problemas.md) | Síntomas, códigos de error y preguntas frecuentes |
| [12. Versionado](12-versionado.md) | `commit`, `log`, `branch`, `tag` y `reset`: snapshots, ramas y tags de `src/` (v1.1) |

### Documentación técnica

- [Recuperación manual](recovery.md) — procedimiento detallado con hashes
  cuando `gvba recover` clasifica un resultado como ambiguo.
- [README del proyecto](../README.md) — instalación para desarrolladores.

## Convención de ejemplos

Los ejemplos usan PowerShell en Windows:

```powershell
gvba status --project "C:\Macros\Reportes"
```

- `<ruta>` indica un valor que debes reemplazar.
- Las opciones se describen en [04. Comandos](04-comandos.md).
- Cuando un ejemplo necesita JSON se muestra `--json` y el resultado se
  presenta recortado.

## Regla de oro

> La salida JSON y los códigos de salida son el contrato para automatizar;
> el texto humano está pensado solo para leerse. Nunca decodifies el éxito
> analizando texto en consola — usa `exit_code` y `safe_operations`
> (ver [06. Automatización con JSON](06-automatizacion-json.md)).
