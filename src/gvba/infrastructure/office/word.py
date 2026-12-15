"""Adaptador Office de Microsoft Word (§8.3, §16, §17)."""

from __future__ import annotations

from pathlib import Path

from gvba.domain.components import Application
from gvba.infrastructure.office import com_utils
from gvba.infrastructure.office.vbide import VbideAdapterBase, retry_if_busy


class WordAdapter(VbideAdapterBase):
    """Word vía ``Word.Application`` + VBIDE (pywin32, hilo STA)."""

    PROG_ID = "Word.Application"
    APPLICATION = Application.WORD

    def _open_document(self, app, path: Path, *, readonly: bool):
        # Documents.Open(FileName, ConfirmConversions, ReadOnly,
        #               AddToRecentFiles, ...)
        # Reintento en sitio si Word rechaza la llamada (ocupado).
        return retry_if_busy(
            lambda: app.Documents.Open(
                str(path),
                False,            # ConfirmConversions
                bool(readonly),   # ReadOnly
                False,            # AddToRecentFiles
            )
        )

    def _close_document(self, doc, *, save: bool) -> None:
        # wdDoNotSaveChanges = 0; True → wdSaveChanges
        doc.Close(SaveChanges=True if save else 0)

    def _quit(self, app) -> None:
        # wdDoNotSaveChanges = 0
        com_utils.quit_with_retry(app, SaveChanges=0)
