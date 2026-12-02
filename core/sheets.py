import csv
import io
import re
import zipfile
from dataclasses import dataclass
from xml.sax.saxutils import escape

from django.db.models import Q
from django.utils import timezone
from django.utils.text import slugify

from .models import ClassSession, LeaveRequest, User

_ILLEGAL_XML_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")
_CSV_FORMULA_PREFIXES = ("=", "+", "-", "@", "\t", "\r")


@dataclass
class AttendanceRow:
    serial: int
    identifier: str
    full_name: str
    email: str
    department: str
    status: str  # "Present", "On Leave", "Absent"
    marked_at: str
    distance_m: float | str


@dataclass
class SessionSheetData:
    session: ClassSession
    rows: list[AttendanceRow]
    present_count: int
    leave_count: int
    absent_count: int
    total_count: int
    started_at_str: str
    ended_at_str: str


def _fmt_dt(dt) -> str:
    if not dt:
        return "-"
    return timezone.localtime(dt).strftime("%Y-%m-%d %H:%M:%S")


def build_session_sheet_data(sess: ClassSession) -> SessionSheetData:
    """Collect ordered Present, On Leave, and Absent rows for a class session."""
    attendances = list(
        sess.attendances.select_related("student").order_by("marked_at", "student__full_name")
    )
    attended_by_student_id = {att.student_id: att for att in attendances}

    session_date = timezone.localtime(sess.created_at).date()
    leave_subject_q = Q(subject__iexact=sess.subject) | Q(subject__iexact="all")
    if sess.course_id:
        leave_subject_q |= Q(subject__iexact=sess.course.code) | Q(subject__iexact=sess.course.name)

    approved_leave_ids = set(
        LeaveRequest.objects.filter(
            status=LeaveRequest.STATUS_APPROVED,
            from_date__lte=session_date,
            to_date__gte=session_date,
        )
        .filter(leave_subject_q)
        .values_list("student_id", flat=True)
    )

    if sess.course_id:
        enrolled_qs = sess.course.students.filter(role=User.ROLE_STUDENT, is_active=True).order_by(
            "identifier", "full_name"
        )
        active_students = list(enrolled_qs)
        if not active_students:
            active_students = list(
                User.objects.filter(role=User.ROLE_STUDENT, is_active=True).order_by("identifier", "full_name")
            )
    else:
        active_students = list(
            User.objects.filter(role=User.ROLE_STUDENT, is_active=True).order_by("identifier", "full_name")
        )

    raw_rows: list[tuple[str, str, str, str, str, str, float | str]] = []

    # 1. Present students (preserve scan order, including if later deactivated)
    for att in attendances:
        st = att.student
        raw_rows.append(
            (
                st.identifier or "-",
                st.full_name,
                st.email,
                st.department or "-",
                "Present",
                _fmt_dt(att.marked_at),
                round(att.distance_m, 1),
            )
        )

    # 2. Active students who did not mark attendance (On Leave or Absent)
    leave_rows = []
    absent_rows = []
    for st in active_students:
        if st.id in attended_by_student_id:
            continue
        if st.id in approved_leave_ids:
            leave_rows.append(
                (
                    st.identifier or "-",
                    st.full_name,
                    st.email,
                    st.department or "-",
                    "On Leave",
                    "-",
                    "-",
                )
            )
        else:
            absent_rows.append(
                (
                    st.identifier or "-",
                    st.full_name,
                    st.email,
                    st.department or "-",
                    "Absent",
                    "-",
                    "-",
                )
            )

    combined = raw_rows + leave_rows + absent_rows
    rows = [
        AttendanceRow(
            serial=idx,
            identifier=item[0],
            full_name=item[1],
            email=item[2],
            department=item[3],
            status=item[4],
            marked_at=item[5],
            distance_m=item[6],
        )
        for idx, item in enumerate(combined, start=1)
    ]

    return SessionSheetData(
        session=sess,
        rows=rows,
        present_count=len(raw_rows),
        leave_count=len(leave_rows),
        absent_count=len(absent_rows),
        total_count=len(rows),
        started_at_str=_fmt_dt(sess.created_at),
        ended_at_str=_fmt_dt(sess.ended_at),
    )


def build_sheet_filename(sess: ClassSession, ext: str) -> str:
    """Return a filesystem-safe attendance sheet filename."""
    subj_slug = slugify(sess.subject).replace("-", "_") or "session"
    stamp = timezone.localtime(sess.created_at).strftime("%Y%m%d_%H%M")
    return f"attendance_{subj_slug}_{stamp}_s{sess.id}.{ext}"


def _sanitize_csv_cell(value) -> str | int | float:
    if isinstance(value, str) and value.startswith(_CSV_FORMULA_PREFIXES):
        return f"'{value}"
    return value


def render_csv_bytes(data: SessionSheetData) -> bytes:
    """Render session attendance sheet as UTF-8 BOM CSV bytes."""
    buf = io.StringIO()
    writer = csv.writer(buf)
    sess = data.session

    course_label = f"{sess.course.code} - {sess.course.name}" if sess.course_id else sess.subject
    writer.writerow(["Attendance Sheet", _sanitize_csv_cell(course_label)])
    writer.writerow(["Session ID", sess.id, "Status", "Live" if sess.is_active else "Ended"])
    writer.writerow(
        [
            "Teacher",
            _sanitize_csv_cell(f"{sess.teacher.full_name} ({sess.teacher.email})"),
            "Location (Lat, Lon)",
            f"{sess.lat:.5f}, {sess.lon:.5f}",
        ]
    )
    writer.writerow(["Started At", data.started_at_str, "Ended At", data.ended_at_str])
    writer.writerow(
        [
            "Summary",
            f"Present: {data.present_count} | On Leave: {data.leave_count} | Absent: {data.absent_count} | Total: {data.total_count}",
        ]
    )
    writer.writerow([])
    writer.writerow(
        ["S.No", "Roll No / ID", "Student Name", "Email", "Department", "Status", "Marked At", "Distance (m)"]
    )

    for row in data.rows:
        writer.writerow(
            [
                row.serial,
                _sanitize_csv_cell(row.identifier),
                _sanitize_csv_cell(row.full_name),
                _sanitize_csv_cell(row.email),
                _sanitize_csv_cell(row.department),
                row.status,
                row.marked_at,
                row.distance_m,
            ]
        )

    writer.writerow([])
    writer.writerow(
        [
            "Total",
            "",
            "",
            "",
            "",
            f"Present: {data.present_count}, On Leave: {data.leave_count}, Absent: {data.absent_count}",
            "Total Students",
            data.total_count,
        ]
    )
    return ("\ufeff" + buf.getvalue()).encode("utf-8")


def _xml_text(value: str) -> str:
    cleaned = _ILLEGAL_XML_RE.sub("", value)
    return escape(cleaned)


def _col_letter(idx_1based: int) -> str:
    result = ""
    n = idx_1based
    while n > 0:
        n, rem = divmod(n - 1, 26)
        result = chr(65 + rem) + result
    return result


def _cell_xml(row_idx: int, col_idx: int, value, style_idx: int = 0) -> str:
    ref = f"{_col_letter(col_idx)}{row_idx}"
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return f'<c r="{ref}" t="n" s="{style_idx}"><v>{value}</v></c>'
    text = _xml_text("" if value is None else str(value))
    return f'<c r="{ref}" t="inlineStr" s="{style_idx}"><is><t xml:space="preserve">{text}</t></is></c>'


def _row_xml(row_idx: int, cells: list[tuple[object, int]]) -> str:
    inner = "".join(
        _cell_xml(row_idx, col_idx, val, style)
        for col_idx, (val, style) in enumerate(cells, start=1)
        if val is not None
    )
    return f'<row r="{row_idx}">{inner}</row>'


def render_xlsx_bytes(data: SessionSheetData) -> bytes:
    """Render session attendance sheet as a valid OpenXML (.xlsx) workbook."""
    sess = data.session

    course_label = f"{sess.course.code} - {sess.course.name}" if sess.course_id else sess.subject
    rows_xml: list[str] = []
    # Row 1: Title
    rows_xml.append(_row_xml(1, [(f"Attendance Sheet - {course_label}", 1)]))
    # Row 2..5: Session metadata
    rows_xml.append(
        _row_xml(
            2,
            [
                ("Session ID", 2),
                (sess.id, 3),
                ("Course / Subject", 2),
                (course_label, 3),
                ("Status", 2),
                ("Live" if sess.is_active else "Ended", 3),
            ],
        )
    )
    rows_xml.append(
        _row_xml(
            3,
            [
                ("Teacher", 2),
                (f"{sess.teacher.full_name} ({sess.teacher.email})", 3),
                ("Started At", 2),
                (data.started_at_str, 3),
                ("Ended At", 2),
                (data.ended_at_str, 3),
            ],
        )
    )
    rows_xml.append(
        _row_xml(
            4,
            [
                ("Geofence GPS", 2),
                (f"{sess.lat:.5f}, {sess.lon:.5f}", 3),
                ("Present", 2),
                (data.present_count, 6),
                ("Absent / Leave", 2),
                (f"{data.absent_count} / {data.leave_count}", 3),
            ],
        )
    )
    # Row 5: blank separator
    # Row 6: Table Header
    headers = ["S.No", "Roll No / ID", "Student Name", "Email", "Department", "Status", "Marked At", "Distance (m)"]
    rows_xml.append(_row_xml(6, [(h, 4) for h in headers]))

    status_style_map = {
        "Present": 6,
        "Absent": 7,
        "On Leave": 8,
    }

    current_row = 7
    for row in data.rows:
        st_style = status_style_map.get(row.status, 5)
        rows_xml.append(
            _row_xml(
                current_row,
                [
                    (row.serial, 5),
                    (row.identifier, 5),
                    (row.full_name, 5),
                    (row.email, 5),
                    (row.department, 5),
                    (row.status, st_style),
                    (row.marked_at, 5),
                    (row.distance_m, 5),
                ],
            )
        )
        current_row += 1

    # Footer summary row
    current_row += 1
    rows_xml.append(
        _row_xml(
            current_row,
            [
                ("Summary", 9),
                (f"Total: {data.total_count}", 9),
                (f"Present: {data.present_count}", 6),
                (f"On Leave: {data.leave_count}", 8),
                (f"Absent: {data.absent_count}", 7),
            ],
        )
    )

    col_widths = [8, 16, 24, 30, 20, 14, 22, 14]
    cols_xml = "".join(
        f'<col min="{i}" max="{i}" width="{w}" customWidth="1"/>' for i, w in enumerate(col_widths, start=1)
    )

    sheet_xml = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">'
        f"<cols>{cols_xml}</cols>"
        f'<sheetData>{"".join(rows_xml)}</sheetData>'
        "</worksheet>"
    )

    styles_xml = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<styleSheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">'
        '<fonts count="6">'
        '<font><sz val="11"/><name val="Calibri"/></font>'
        '<font><b/><sz val="14"/><color rgb="FF1E293B"/><name val="Calibri"/></font>'
        '<font><b/><sz val="11"/><color rgb="FF1E293B"/><name val="Calibri"/></font>'
        '<font><b/><sz val="11"/><color rgb="FF166534"/><name val="Calibri"/></font>'
        '<font><b/><sz val="11"/><color rgb="FF991B1B"/><name val="Calibri"/></font>'
        '<font><b/><sz val="11"/><color rgb="FF92400E"/><name val="Calibri"/></font>'
        "</fonts>"
        '<fills count="7">'
        '<fill><patternFill patternType="none"/></fill>'
        '<fill><patternFill patternType="gray125"/></fill>'
        '<fill><patternFill patternType="solid"><fgColor rgb="FFEEF2FF"/></patternFill></fill>'
        '<fill><patternFill patternType="solid"><fgColor rgb="FFDCFCE7"/></patternFill></fill>'
        '<fill><patternFill patternType="solid"><fgColor rgb="FFFEE2E2"/></patternFill></fill>'
        '<fill><patternFill patternType="solid"><fgColor rgb="FFFEF3C7"/></patternFill></fill>'
        '<fill><patternFill patternType="solid"><fgColor rgb="FFF8FAFC"/></patternFill></fill>'
        "</fills>"
        '<borders count="2">'
        "<border><left/><right/><top/><bottom/><diagonal/></border>"
        '<border>'
        '<left style="thin"><color rgb="FFCBD5E1"/></left>'
        '<right style="thin"><color rgb="FFCBD5E1"/></right>'
        '<top style="thin"><color rgb="FFCBD5E1"/></top>'
        '<bottom style="thin"><color rgb="FFCBD5E1"/></bottom>'
        "<diagonal/>"
        "</border>"
        "</borders>"
        '<cellStyleXfs count="1"><xf numFmtId="0" fontId="0" fillId="0" borderId="0"/></cellStyleXfs>'
        '<cellXfs count="10">'
        '<xf numFmtId="0" fontId="0" fillId="0" borderId="0" xfId="0"/>'
        '<xf numFmtId="0" fontId="1" fillId="0" borderId="0" xfId="0" applyFont="1"/>'
        '<xf numFmtId="0" fontId="2" fillId="6" borderId="1" xfId="0" applyFont="1" applyFill="1" applyBorder="1"/>'
        '<xf numFmtId="0" fontId="0" fillId="0" borderId="1" xfId="0" applyBorder="1"/>'
        '<xf numFmtId="0" fontId="2" fillId="2" borderId="1" xfId="0" applyFont="1" applyFill="1" applyBorder="1"/>'
        '<xf numFmtId="0" fontId="0" fillId="0" borderId="1" xfId="0" applyBorder="1"/>'
        '<xf numFmtId="0" fontId="3" fillId="3" borderId="1" xfId="0" applyFont="1" applyFill="1" applyBorder="1"/>'
        '<xf numFmtId="0" fontId="4" fillId="4" borderId="1" xfId="0" applyFont="1" applyFill="1" applyBorder="1"/>'
        '<xf numFmtId="0" fontId="5" fillId="5" borderId="1" xfId="0" applyFont="1" applyFill="1" applyBorder="1"/>'
        '<xf numFmtId="0" fontId="2" fillId="6" borderId="1" xfId="0" applyFont="1" applyFill="1" applyBorder="1"/>'
        "</cellXfs>"
        "</styleSheet>"
    )

    content_types_xml = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
        '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
        '<Default Extension="xml" ContentType="application/xml"/>'
        '<Override PartName="/xl/workbook.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet.main+xml"/>'
        '<Override PartName="/xl/worksheets/sheet1.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.worksheet+xml"/>'
        '<Override PartName="/xl/styles.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.styles+xml"/>'
        "</Types>"
    )

    root_rels_xml = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
        '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="xl/workbook.xml"/>'
        "</Relationships>"
    )

    workbook_rels_xml = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
        '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/worksheet" Target="worksheets/sheet1.xml"/>'
        '<Relationship Id="rId2" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/styles" Target="styles.xml"/>'
        "</Relationships>"
    )

    workbook_xml = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<workbook xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main" '
        'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships">'
        '<sheets><sheet name="Attendance Sheet" sheetId="1" r:id="rId1"/></sheets>'
        "</workbook>"
    )

    out = io.BytesIO()
    with zipfile.ZipFile(out, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("[Content_Types].xml", content_types_xml)
        zf.writestr("_rels/.rels", root_rels_xml)
        zf.writestr("xl/workbook.xml", workbook_xml)
        zf.writestr("xl/_rels/workbook.xml.rels", workbook_rels_xml)
        zf.writestr("xl/styles.xml", styles_xml)
        zf.writestr("xl/worksheets/sheet1.xml", sheet_xml)
    return out.getvalue()
