"""构造最小 XLSX，直接指定公式与缓存，避免表格软件打开后重算并掩盖反例。"""
import base64
import io
import zipfile


def workbook(rows, *, sheet="规则", filename="金额.xlsx", shared=None):
    stream = io.BytesIO()
    ns = 'xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main"'
    rel = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
    with zipfile.ZipFile(stream, "w", compression=zipfile.ZIP_DEFLATED) as archive:
        archive.writestr("xl/workbook.xml",
                         f'<workbook {ns} xmlns:r="{rel}"><sheets><sheet name="{sheet}" '
                         'sheetId="1" r:id="rId1"/></sheets></workbook>')
        archive.writestr("xl/_rels/workbook.xml.rels",
                         '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
                         f'<Relationship Id="rId1" Type="{rel}/worksheet" Target="worksheets/sheet1.xml"/>'
                         '</Relationships>')
        if shared is not None:
            archive.writestr("xl/sharedStrings.xml", f'<sst {ns}>{shared}</sst>')
        archive.writestr("xl/worksheets/sheet1.xml", f'<worksheet {ns}><sheetData>{rows}</sheetData></worksheet>')
    return {"filename": filename, "data": base64.b64encode(stream.getvalue()).decode()}


def amounts(changes=None):
    """基准表有五行数据。changes 按原始单元格坐标替换 XML，以便精确控制缺值和公式。"""
    table = (("编号", "金额"), ("单一", 5), ("单二", 5), ("单三", 5), (3, 5), ("单五", 5))
    rows = []
    for number, values in enumerate(table, 1):
        cells = []
        for col, value in zip("AB", values):
            ref = f"{col}{number}"
            if changes and ref in changes:
                cells.append(changes[ref])
            elif isinstance(value, str):
                cells.append(f'<c r="{ref}" t="inlineStr"><is><t>{value}</t></is></c>')
            else:
                cells.append(f'<c r="{ref}"><v>{value}</v></c>')
        rows.append(f'<row r="{number}">{"".join(cells)}</row>')
    return workbook("".join(rows))


def formula_sample():
    return amounts({
        "B2": '<c r="B2"><f>2+3</f><v>5</v></c>',
        "B3": '<c r="B3"><f>2+3</f></c>',
        "B4": '<c r="B4"><f>2+3</f><v>4</v></c>',
        "A5": '<c r="A5"><f>2+1</f><v/></c>',
        "B5": '<c r="B5"><f>2+3</f></c>',
    })
