"""CHIEF 5.0 Phase 6 — Native Microsoft PowerPoint COM Automation (`pywin32`)."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from .com_worker import MSO_AUTOMATION_SECURITY_FORCE_DISABLE, OfficeCOMWorker, com_available, ensure_safe_output_path, get_office_com_worker

# PowerPoint COM constants
_PP_LAYOUT_TITLE = 1
_PP_LAYOUT_TITLE_TEXT = 2
_PP_LAYOUT_BLANK = 12
_PP_SAVE_AS_PDF = 32
_PP_SAVE_AS_MP4 = 39
_PP_EFFECT_FADE = 10
_PP_EFFECT_FLY_IN = 2
_PP_EFFECT_APPEAR = 1
_PP_TRANSITION_FADE = 257
_PP_TRANSITION_MORPH = 3953


def _rgb_int(r: int, g: int, b: int) -> int:
    return (int(b) << 16) | (int(g) << 8) | int(r)


class PowerPointCOMAdapter:
    """Creates, formats, animates, and exports real PowerPoint `.pptx` decks via native COM."""

    def __init__(self, *, worker: OfficeCOMWorker | None = None) -> None:
        self.worker = worker or get_office_com_worker()

    def create_presentation(
        self,
        output_path: str | Path,
        slides_spec: list[dict[str, Any]],
        *,
        theme_bg_rgb: tuple[int, int, int] = (15, 29, 54),       # Selen Cosmic Navy
        accent_rgb: tuple[int, int, int] = (121, 191, 237),      # Selen Ice Cyan
        secondary_rgb: tuple[int, int, int] = (124, 135, 220),   # Selen Amethyst
        text_rgb: tuple[int, int, int] = (238, 246, 255),
        animate: bool = True,
        transition: str = "fade",
        footer_text: str = "CHIEF 5.0",
        pdf_path: str | Path | None = None,
        mp4_path: str | Path | None = None,
        allow_overwrite: bool = False,
    ) -> dict[str, Any]:
        if not com_available():
            return {"ok": False, "error": "pywin32 COM is not available in this environment."}
        out = ensure_safe_output_path(output_path, allow_overwrite=allow_overwrite)
        pdf_out = ensure_safe_output_path(pdf_path, allow_overwrite=allow_overwrite) if pdf_path else None
        mp4_out = ensure_safe_output_path(mp4_path, allow_overwrite=allow_overwrite) if mp4_path else None

        def _job() -> dict[str, Any]:
            import win32com.client  # type: ignore

            app = None
            pres = None
            morph_supported = False
            animations_applied = 0
            try:
                app = win32com.client.DispatchEx("PowerPoint.Application")
                try:
                    app.AutomationSecurity = MSO_AUTOMATION_SECURITY_FORCE_DISABLE
                except Exception:
                    pass
                ver_str = str(getattr(app, "Version", "0"))
                try:
                    ver_major = float(ver_str.split(".")[0])
                except Exception:
                    ver_major = 0.0
                morph_supported = ver_major >= 16.0

                pres = app.Presentations.Add(WithWindow=False)
                # Widescreen 16:9 (960 x 540 pt)
                pres.PageSetup.SlideWidth = 960
                pres.PageSetup.SlideHeight = 540

                for idx, spec in enumerate(slides_spec, start=1):
                    kind = str(spec.get("kind") or ("title" if idx == 1 else "content")).lower()
                    layout = _PP_LAYOUT_TITLE if kind == "title" else _PP_LAYOUT_TITLE_TEXT
                    slide = pres.Slides.Add(idx, layout)

                    # Coherent Selen Cosmic Glass background + top accent bar
                    slide.FollowMasterBackground = False
                    slide.Background.Fill.Solid()
                    slide.Background.Fill.ForeColor.RGB = _rgb_int(*theme_bg_rgb)
                    bar = slide.Shapes.AddShape(1, 0, 0, 960, 6)  # msoShapeRectangle
                    bar.Fill.Solid()
                    bar.Fill.ForeColor.RGB = _rgb_int(*(accent_rgb if idx % 2 else secondary_rgb))
                    bar.Line.Visible = False

                    title_txt = str(spec.get("title") or f"Slide {idx}")
                    if slide.Shapes.HasTitle:
                        tr = slide.Shapes.Title.TextFrame.TextRange
                        tr.Text = title_txt
                        tr.Font.Color.RGB = _rgb_int(*text_rgb)
                        tr.Font.Bold = True
                        tr.Font.Size = 36 if kind == "title" else 28

                    bullets = [str(b) for b in (spec.get("bullets") or []) if str(b).strip()]
                    subtitle = str(spec.get("subtitle") or "").strip()
                    if kind == "title" and subtitle and slide.Shapes.Placeholders.Count >= 2:
                        sr = slide.Shapes.Placeholders(2).TextFrame.TextRange
                        sr.Text = subtitle
                        sr.Font.Color.RGB = _rgb_int(*accent_rgb)
                        sr.Font.Size = 18
                    elif bullets and slide.Shapes.Placeholders.Count >= 2:
                        br = slide.Shapes.Placeholders(2).TextFrame.TextRange
                        br.Text = "\r".join(bullets)
                        br.Font.Color.RGB = _rgb_int(*text_rgb)
                        br.Font.Size = 18

                    # Optional speaker notes
                    notes = str(spec.get("notes") or "").strip()
                    if notes:
                        try:
                            slide.NotesPage.Shapes.Placeholders(2).TextFrame.TextRange.Text = notes
                        except Exception:
                            pass

                    # Optional table
                    table_rows = spec.get("table")
                    if isinstance(table_rows, list) and table_rows and isinstance(table_rows[0], list):
                        rc = len(table_rows)
                        cc = max(len(r) for r in table_rows)
                        tshape = slide.Shapes.AddTable(rc, cc, 60, 180, 840, min(280, rc * 38))
                        for ri, row in enumerate(table_rows):
                            for ci, val in enumerate(row):
                                tshape.Table.Cell(ri + 1, ci + 1).Shape.TextFrame.TextRange.Text = str(val)

                    # Optional embedded image
                    img_path = str(spec.get("image_path") or "").strip()
                    if img_path and Path(img_path).is_file():
                        try:
                            slide.Shapes.AddPicture(str(Path(img_path).resolve()), False, True, 540, 140, 360, 260)
                        except Exception:
                            pass

                    # Optional native PowerPoint chart
                    chart_spec = spec.get("chart")
                    if isinstance(chart_spec, dict) and chart_spec.get("categories") and chart_spec.get("values"):
                        try:
                            cshape = slide.Shapes.AddChart2(-1, 51, 500, 145, 410, 300)  # xlColumnClustered
                            ch = cshape.Chart
                            wb_c = ch.ChartData.Workbook
                            ws_c = wb_c.Worksheets(1)
                            ws_c.Cells(1, 1).Value = str(chart_spec.get("x_label") or "Category")
                            ws_c.Cells(1, 2).Value = str(chart_spec.get("series_name") or "Value")
                            cats = list(chart_spec["categories"])
                            vals = list(chart_spec["values"])
                            for ci, (cat_v, num_v) in enumerate(zip(cats, vals), start=2):
                                ws_c.Cells(ci, 1).Value = str(cat_v)
                                ws_c.Cells(ci, 2).Value = float(num_v)
                            ch.SetSourceData(f"'{ws_c.Name}'!$A$1:$B${len(cats) + 1}")
                            if chart_spec.get("title"):
                                ch.HasTitle = True
                                ch.ChartTitle.Text = str(chart_spec["title"])
                            try:
                                wb_c.Close(SaveChanges=False)
                            except Exception:
                                pass
                        except Exception:
                            pass

                    # Optional footer & slide number
                    try:
                        slide.HeadersFooters.Footer.Visible = True
                        slide.HeadersFooters.Footer.Text = footer_text
                        slide.HeadersFooters.SlideNumber.Visible = True
                    except Exception:
                        pass

                    # Transition (honest Morph reporting)
                    if transition.lower() == "morph" and morph_supported:
                        try:
                            slide.SlideShowTransition.EntryEffect = _PP_TRANSITION_MORPH
                        except Exception:
                            slide.SlideShowTransition.EntryEffect = _PP_TRANSITION_FADE
                    elif transition.lower() != "none":
                        try:
                            slide.SlideShowTransition.EntryEffect = _PP_TRANSITION_FADE
                            slide.SlideShowTransition.Duration = 0.6
                        except Exception:
                            pass

                    # Entrance animations
                    if animate and slide.Shapes.HasTitle:
                        try:
                            slide.TimeLine.MainSequence.AddEffect(
                                Shape=slide.Shapes.Title,
                                effectId=_PP_EFFECT_FLY_IN if idx == 1 else _PP_EFFECT_FADE,
                                trigger=1,
                            )
                            animations_applied += 1
                        except Exception:
                            pass

                pres.SaveAs(str(out))
                exported_pdf = ""
                if pdf_out is not None:
                    pres.SaveAs(str(pdf_out), _PP_SAVE_AS_PDF)
                    exported_pdf = str(pdf_out)
                exported_mp4 = ""
                mp4_note = ""
                if mp4_out is not None:
                    if ver_major >= 15.0:
                        try:
                            pres.CreateVideo(str(mp4_out), False, 3, 720, 24, 75)
                            exported_mp4 = str(mp4_out)
                        except Exception as exc_mp4:
                            mp4_note = f"MP4 export unavailable: {exc_mp4}"
                    else:
                        mp4_note = f"Office {ver_str} does not support CreateVideo MP4 export."

                return {
                    "ok": True,
                    "path": str(out),
                    "pdf_path": exported_pdf,
                    "mp4_path": exported_mp4,
                    "mp4_note": mp4_note,
                    "slide_count": int(pres.Slides.Count),
                    "office_version": ver_str,
                    "morph_supported": morph_supported,
                    "animations_applied": animations_applied,
                }
            finally:
                if pres is not None:
                    try:
                        pres.Close()
                    except Exception:
                        pass
                if app is not None:
                    try:
                        app.Quit()
                    except Exception:
                        pass

        return self.worker.run(_job, timeout_s=90.0)
