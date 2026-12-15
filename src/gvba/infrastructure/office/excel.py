"""Adaptador Office de Microsoft Excel (§8.3, §16, §17)."""

from __future__ import annotations

from pathlib import Path

from gvba.domain.components import Application
from gvba.infrastructure.office import com_utils
from gvba.infrastructure.office.vbide import VbideAdapterBase, retry_if_busy


class ExcelAdapter(VbideAdapterBase):
    """Excel vía ``Excel.Application`` + VBIDE (pywin32, hilo STA)."""

    PROG_ID = "Excel.Application"
    APPLICATION = Application.EXCEL

    def _open_document(self, app, path: Path, *, readonly: bool):
        # Workbooks.Open(Filename, UpdateLinks, Password, WriteResPassword,
        #               ReadOnly, Format, Delimiter, Editable, Notify,
        #               Converter, AddToMru)
        # El primer acceso puede ser rechazado si Excel está ocupado:
        # reintento en sitio con backoff (retry_if_busy).
        return retry_if_busy(
            lambda: app.Workbooks.Open(
                str(path),
                0,      # UpdateLinks = xlUpdateLinksNever
                None,   # Password
                None,   # WriteResPassword
                bool(readonly),
                None,   # Format
                None,   # Delimiter
                None,   # Editable
                None,   # Notify
                None,   # Converter
                False,  # AddToMru
            )
        )

    def _close_document(self, doc, *, save: bool) -> None:
        doc.Close(SaveChanges=bool(save))

    def _quit(self, app) -> None:
        com_utils.quit_with_retry(app, SaveChanges=False)
