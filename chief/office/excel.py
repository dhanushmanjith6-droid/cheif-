"""CHIEF 5.0 Phase 6 — Native Microsoft Excel COM Automation (`pywin32`)."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from .com_worker import MSO_AUTOMATION_SECURITY_FORCE_DISABLE, OfficeCOMWorker, com_available, ensure_safe_output_path, get_office_com_worker

_XL_TYPE_PDF = 0
_XL_COLUMN_CLUSTERED = 51
_XL_SRC_RANGE = 1


def build_formula_from_request(request_text: str, *, col_letter: str = "B", start_row: int = 2, end_row: int = 20) -> str:
    """Translate common natural-language Excel requests into verified formula syntax."""
    low = str(request_text or "").strip().lower()
    rng = f"{col_letter}{start_row}:{col_letter}{end_row}"
    if "average" in low or "mean" in low:
        return f"=AVERAGE({rng})"
    if "count if" in low or "countif" in low or "countifs" in low:
        return f'=COUNTIF({rng}, ">0")'
    if "sum if" in low or "sumif" in low or "sumifs" in low:
        return f'=SUMIF({rng}, ">0")'
    if "max" in low or "highest" in low:
        return f"=MAX({rng})"
    if "min" in low or "lowest" in low:
        return f"=MIN({rng})"
    if "xlookup" in low:
        return f"=XLOOKUP(E2, A{start_row}:A{end_row}, {rng})"
    if "vlookup" in low:
        return f"=VLOOKUP(E2, A{start_row}:{col_letter}{end_row}, 2, FALSE)"
    if "index" in low and "match" in low:
        return f"=INDEX({rng}, MATCH(E2, A{start_row}:A{end_row}, 0))"
    return f"=SUM({rng})"


class ExcelCOMAdapter:
    """Creates real Excel `.xlsx` workbooks, formulas, tables, charts, formatting & PDF via COM."""

    def __init__(self, *, worker: OfficeCOMWorker | None = None) -> None:
        self.worker = worker or get_office_com_worker()

    def create_dashboard_workbook(
        self,
        output_path: str | Path,
        rows: list[list[Any]],
        *,
        sheet_name: str = "Data",
        formulas: dict[str, str] | None = None,
        add_chart: bool = True,
        chart_title: str = "Summary Chart",
        freeze_header: bool = True,
        add_conditional_formatting: bool = True,
        add_pivot: bool = False,
        pdf_path: str | Path | None = None,
        allow_overwrite: bool = False,
    ) -> dict[str, Any]:
        if not com_available():
            return {"ok": False, "error": "pywin32 COM is not available in this environment."}
        out = ensure_safe_output_path(output_path, allow_overwrite=allow_overwrite)
        pdf_out = ensure_safe_output_path(pdf_path, allow_overwrite=allow_overwrite) if pdf_path else None

        def _job() -> dict[str, Any]:
            import win32com.client  # type: ignore

            app = None
            wb = None
            try:
                app = win32com.client.DispatchEx("Excel.Application")
                app.Visible = False
                app.DisplayAlerts = False
                try:
                    app.AutomationSecurity = MSO_AUTOMATION_SECURITY_FORCE_DISABLE
                except Exception:
                    pass
                ver_str = str(getattr(app, "Version", "0"))
                wb = app.Workbooks.Add()
                ws = wb.Worksheets(1)
                ws.Name = str(sheet_name)[:31]

                if rows:
                    r_count = len(rows)
                    c_count = max(len(r) for r in rows)
                    padded = [list(r) + [""] * (c_count - len(r)) for r in rows]
                    ws.Range(ws.Cells(1, 1), ws.Cells(r_count, c_count)).Value = padded
                    # Format header row
                    hdr = ws.Range(ws.Cells(1, 1), ws.Cells(1, c_count))
                    hdr.Font.Bold = True
                    hdr.Interior.Color = (54 << 16) | (29 << 8) | 15
                    hdr.Font.Color = (255 << 16) | (246 << 8) | 238
                    # Create structured Excel Table (`ListObject`)
                    try:
                        tbl = ws.ListObjects.Add(_XL_SRC_RANGE, ws.Range(ws.Cells(1, 1), ws.Cells(r_count, c_count)), None, 1)
                        tbl.Name = "ChiefDataTable"
                    except Exception:
                        pass
                    ws.Columns.AutoFit()

                if freeze_header:
                    try:
                        ws.Rows(2).Select()
                        app.ActiveWindow.FreezePanes = True
                    except Exception:
                        pass

                computed: dict[str, Any] = {}
                if formulas:
                    for cell_addr, formula in formulas.items():
                        ws.Range(cell_addr).Formula = formula
                    app.CalculateFull()
                    for cell_addr in formulas:
                        computed[cell_addr] = ws.Range(cell_addr).Value

                chart_created = False
                if add_chart and rows and len(rows) >= 2 and len(rows[0]) >= 2:
                    try:
                        ch_obj = ws.ChartObjects().Add(Left=360, Top=20, Width=460, Height=280)
                        ch = ch_obj.Chart
                        ch.ChartType = _XL_COLUMN_CLUSTERED
                        ch.SetSourceData(ws.Range(ws.Cells(1, 1), ws.Cells(len(rows), min(len(rows[0]), 2))))
                        ch.HasTitle = True
                        ch.ChartTitle.Text = chart_title
                        chart_created = True
                    except Exception:
                        chart_created = False

                cond_fmt_applied = False
                if add_conditional_formatting and rows and len(rows) >= 3 and len(rows[0]) >= 2:
                    try:
                        # Apply clean ColorScale / DataBar conditional formatting on numeric column
                        num_col = len(rows[0])
                        rng_cf = ws.Range(ws.Cells(2, num_col), ws.Cells(len(rows), num_col))
                        rng_cf.FormatConditions.AddDatabar()
                        cond_fmt_applied = True
                    except Exception:
                        cond_fmt_applied = False

                pivot_created = False
                if add_pivot and rows and len(rows) >= 3 and len(rows[0]) >= 2:
                    try:
                        ws_piv = wb.Worksheets.Add(After=ws)
                        ws_piv.Name = "PivotSummary"
                        src_addr = ws.Range(ws.Cells(1, 1), ws.Cells(len(rows), len(rows[0])))
                        pcache = wb.PivotCaches().Create(SourceType=1, SourceData=src_addr)
                        ptbl = pcache.CreatePivotTable(TableDestination=ws_piv.Range("A3"), TableName="ChiefPivot")
                        ptbl.PivotFields(str(rows[0][0])).Orientation = 1  # xlRowField
                        ptbl.AddDataField(ptbl.PivotFields(str(rows[0][-1])), f"Sum of {rows[0][-1]}", -4157)  # xlSum
                        pivot_created = True
                    except Exception:
                        pivot_created = False

                wb.SaveAs(str(out))
                exported_pdf = ""
                if pdf_out is not None:
                    wb.ExportAsFixedFormat(_XL_TYPE_PDF, str(pdf_out))
                    exported_pdf = str(pdf_out)

                return {
                    "ok": True,
                    "path": str(out),
                    "pdf_path": exported_pdf,
                    "sheet_name": ws.Name,
                    "row_count": len(rows),
                    "computed_formulas": computed,
                    "chart_created": chart_created,
                    "conditional_formatting_applied": cond_fmt_applied,
                    "pivot_created": pivot_created,
                    "office_version": ver_str,
                }
            finally:
                if wb is not None:
                    try:
                        wb.Close(SaveChanges=False)
                    except Exception:
                        pass
                if app is not None:
                    try:
                        app.Quit()
                    except Exception:
                        pass

        return self.worker.run(_job, timeout_s=90.0)
