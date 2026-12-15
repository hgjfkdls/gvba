# 10. Seguridad

Cómo protege GVBA tus documentos y qué necesitas configurar (y lo que la
herramienta **nunca** hará por ti).

## 1. Políticas obligatorias de la herramienta

1. No modificar con configuración inválida.
2. No sobrescribir conflictos.
3. No forzar cierre de Excel o Word.
4. No desbloquear proyectos VBA protegidos.
5. No cambiar la configuración de seguridad de Office.
6. No ejecutar macros durante apertura, exportación, importación o verificación.
7. No almacenar contraseñas en archivos del proyecto.
8. No ejecutar scripts arbitrarios durante la sincronización (`scripts/` solo
   se aloja como archivos).
9. No modificar componentes no administrados.
10. No reportar éxito hasta confirmar contenido y estado.

## 2. Acceso programático al modelo VBA (requisito manual)

Para leer y escribir código VBA, Office exige tener habilitada la opción:

> **"Confiar en el acceso programático al modelo de objetos VBA"**

GVBA **nunca** la activa automáticamente (es una decisión de seguridad del
usuario). Sin ella, los comandos que necesitan VBProject terminan con exit `8`
(`E_VBA_ACCESS_DENIED`) y el mensaje te lo recuerda.

### Excel (Microsoft 365 / 2021 / 2019)

1. Archivo → Opciones → Centro de confianza → Configuración del Centro de
   confianza…
2. Configuración para macros → **"Confiar en el acceso programático al modelo
   de objetos VBA"** → marcar.
3. Aceptar → Aceptar.
4. Reinicia Excel si estaba abierto.

### Word

1. Archivo → Opciones → Centro de confianza → Configuración del Centro de
   confianza…
2. Configuración para macros → misma casilla → marcar.
3. Aceptar → Aceptar. Reinicia Word.

### Recomendación

Actívalo **solo en las máquinas que sincronicen** con GVBA y desactívalo en
el resto. Alternativa más restrictiva: usar una cuenta de usuario dedicada.

## 3. Cómo automatiza Office (y qué no hace)

- Ejecuta en un **hilo STA** (`pythoncom.CoInitialize` / `CoUninitialize` en
  `finally`).
- Crea **instancias propias aisladas** (`DispatchEx`): nunca se conecta a un
  Excel/Word que ya estés usando.
- **Deshabilita las macros** en la instancia creada (`AutomationSecurity`)
  sin cambiar tu configuración global.
- **Sin UI ni diálogos**: si Office necesitaría interacción, aborta con
  diagnóstico en lugar de bloquearte.
- Cierra los documentos y aplicaciones que la herramienta abre.
- **Nunca mata** procesos de Office preexistentes; si detecta una fuga de una
  instancia propia, registra PID y evidencia para diagnóstico.
- **No cierra tu documento abierto**: si el archivo está en uso, la operación
  de mutación se detiene con exit `7` y te pide cerrarlo.

## 4. Documentos firmados

Modificar código VBA invalida normalmente la firma digital.

- Si se detecta una firma, **`push` queda bloqueado por defecto** (exit `6`,
  `E_SIGNATURE_DETECTED`). `pull` puede continuar: no modifica el documento.
- Si necesitas publicar de todas formas:

  ```powershell
  gvba push --allow-signature-loss --dry-run --project <ruta>   # ver el plan
  gvba push --allow-signature-loss --yes --project <ruta>       # confirmar
  ```

  `--allow-signature-loss` exige respaldo (se crea automáticamente) y
  confirmación explícita; en modo no interactivo también exige `--yes`.
- La herramienta **no firma ni restaura firmas**: deberás re-firmar el
  documento tú mismo con tu flujo habitual de certificados.

La detección cubre la firma del paquete OOXML y una heurística sobre
`vbaProject.bin`; es solo lectura y nunca modifica el archivo.

## 5. Proyectos VBA protegidos (con contraseña)

- El inventario puede fallar y se reporta claramente.
- `push`/`pull` que requieran acceso al código se **abortan** (exit `8`).
- **No se admiten contraseñas** por argumento, configuración ni variable de
  entorno: GVBA no tiene forma de desbloquear tu proyecto y no la buscará.

## 6. Concurrencia y locks

| Lock | Ubicación | Protege |
|---|---|---|
| Proyecto | `<proyecto>\.gvba\locks\sync.lock` | Una mutación a la vez por proyecto |
| Documento | `%LOCALAPPDATA%\GVBA\locks\document-<hash16>.lock` | Dos proyectos distintos apuntando al mismo archivo |

Comportamiento:

- **Mutaciones** (`push`, `pull`, `backup`, `set-document`, `recover` y
  `--dry-run`): no esperan → si está ocupado, exit `12` de inmediato.
- **Lecturas** (`status`, `diff`, `validate`): esperan hasta 5 segundos; si
  expira → exit `12`.
- El lock de documento indica **qué proyecto** lo retiene.
- Un lock con PID inexistente no se destruye a ciegas: también se inspecciona
  el journal. Si se reclama (stale), el lock anterior se conserva renombrado
  como evidencia.
- El orden de adquisición es fijo: lock de proyecto → lock de documento.

En `--dry-run` se adquieren los locks igual que en una mutación real: dos
`--dry-run` simultáneos sobre el mismo proyecto no se entrelazan.

## 7. Qué NO hace la herramienta (resumen anti-promesas)

- No activa "Confiar en el acceso programático" por ti.
- No guarda ni procesa contraseñas de proyectos VBA.
- No cambia tu configuración de macros, seguridad o Centro de confianza.
- No ejecuta macros, ni tus `scripts/`, ni contenido de los módulos.
- No cierra ni mata instancias de Office que no creó.
- No toca componentes fuera del alcance administrado.
- No sincroniza en segundo plano ni vigila carpetas.
- No envía tu código a ningún lado: todo es local.

## 8. Datos sensibles en logs y salida

- Los valores de `.env` **nunca** se registran en logs ni en `--verbose`.
- No se registran contraseñas, código completo de módulos por defecto, ni
  binarios `.frx`.
- En `--json` sí se exponen rutas: son necesarias para automatización local.
  Si compartes logs o envelopes, revisa `project.root` y `document` antes de
  publicarlos.
