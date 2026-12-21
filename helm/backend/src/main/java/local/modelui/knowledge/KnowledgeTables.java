package local.modelui.knowledge;

import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.node.ObjectNode;
import java.io.ByteArrayInputStream;
import java.net.URI;
import java.nio.charset.StandardCharsets;
import java.util.ArrayList;
import java.util.Base64;
import java.util.HashMap;
import java.util.HashSet;
import java.util.List;
import java.util.Locale;
import java.util.Map;
import java.util.zip.ZipEntry;
import java.util.zip.ZipInputStream;
import javax.xml.parsers.DocumentBuilderFactory;
import local.modelui.core.ApiError;
import local.modelui.core.J;
import org.w3c.dom.Document;
import org.w3c.dom.Element;
import org.w3c.dom.Node;
import org.w3c.dom.NodeList;
import org.xml.sax.helpers.DefaultHandler;

/** 导入限制与行号在预览和正式写入时共用。 */
final class KnowledgeTables {
    record Row(int number, List<String> values) {}
    record Sheet(String name, List<String> columns, List<Row> rows) {}
    private static final int ROWS = 500, COLS = 80;
    private static ApiError bad(String msg) { return new ApiError(422, "TABLE_INVALID", msg); }

    static Sheet read(JsonNode file) {
        String name = Knowledge.text(file,"filename",240);
        byte[] data;
        try { data = Base64.getDecoder().decode(file.path("data").asText()); }
        catch (IllegalArgumentException e) { throw bad("文件编码错误。"); }
        if (data.length == 0 || data.length > 700_000) throw bad("请选择不超过 700 KB 的非空文件。");
        String ext = name.toLowerCase(Locale.ROOT);
        try {
            if (ext.endsWith(".csv")) {
                String csv = StandardCharsets.UTF_8.newDecoder().decode(java.nio.ByteBuffer.wrap(data)).toString();
                return sheet("", csv(csv.startsWith("\uFEFF") ? csv.substring(1) : csv));
            }
            if (ext.endsWith(".xlsx")) return xlsx(data);
            throw bad("目前支持 UTF-8 CSV 和 XLSX 的首个工作表。");
        } catch (ApiError e) { throw e; }
        catch (Exception e) { throw bad("无法解析表格，请检查文件格式和编码。"); }
    }

    private static Sheet sheet(String name, List<Row> rows) {
        if (rows.isEmpty()) throw bad("缺少表头。");
        List<String> columns = rows.remove(0).values.stream().map(String::strip).toList();
        if (columns.isEmpty() || columns.size() > COLS || new HashSet<>(columns).size() != columns.size()
                || columns.stream().anyMatch(c -> c.isEmpty() || c.length() > 100)) throw bad("表头必须非空且唯一，每张表最多 80 列。");
        for (Row r : rows) {
            if (r.values.size() > columns.size()) throw bad("第 " + r.number + " 行超出表头列数。");
            if (r.values.stream().anyMatch(v -> v.length() > 4000)) throw bad("第 " + r.number + " 行存在超过 4000 字的单元格。");
        }
        if (rows.isEmpty() || rows.size() > ROWS) throw bad("单次导入需要 1 至 500 行数据。");
        return new Sheet(name, columns, rows);
    }

    private static List<Row> csv(String s) {
        List<Row> rows = new ArrayList<>();
        List<String> cells = new ArrayList<>();
        StringBuilder field = new StringBuilder();
        boolean quoted = false, closed = false;
        int row = 1, line = 1;
        for (int i = 0; i <= s.length(); i++) {
            boolean end = i == s.length();
            char ch = end ? '\n' : s.charAt(i);
            if (quoted) {
                if (end) throw bad("第 " + row + " 行的引号未闭合。");
                if (ch == '"') {
                    if (i + 1 < s.length() && s.charAt(i + 1) == '"') { field.append('"'); i++; }
                    else { quoted = false; closed = true; }
                } else { field.append(ch); if (ch == '\n') line++; }
            } else if (ch == ',' || ch == '\r' || ch == '\n') {
                cells.add(field.toString()); field.setLength(0); closed = false;
                if (cells.size() > COLS) throw bad("第 " + row + " 行超过 80 列。");
                if (ch != ',') {
                    if (cells.stream().anyMatch(v -> !v.isBlank())) rows.add(new Row(row,cells));
                    if (rows.size() > ROWS + 1) throw bad("单次导入最多 500 行。");
                    if (ch == '\r' && i + 1 < s.length() && s.charAt(i + 1) == '\n') i++;
                    row = ++line; cells = new ArrayList<>();
                }
            } else if (ch == '"' && !closed && field.length() == 0) quoted = true;
            else if (closed || ch == '"') throw bad("第 " + row + " 行 CSV 引号位置错误。");
            else field.append(ch);
        }
        return rows;
    }

    private static Document xml(Map<String,byte[]> entries, String path) throws Exception {
        byte[] data = entries.get(path);
        if (data == null) throw bad("工作簿缺少 " + path + "。");
        var f = DocumentBuilderFactory.newInstance();
        f.setNamespaceAware(true);
        f.setFeature("http://apache.org/xml/features/disallow-doctype-decl", true);
        f.setAttribute(javax.xml.XMLConstants.ACCESS_EXTERNAL_DTD, "");
        f.setAttribute(javax.xml.XMLConstants.ACCESS_EXTERNAL_SCHEMA, "");
        var builder = f.newDocumentBuilder();
        builder.setErrorHandler(new DefaultHandler());
        return builder.parse(new ByteArrayInputStream(data));
    }
    private static NodeList elements(Element node, String tag) { return node.getElementsByTagNameNS("*",tag); }
    private static String strings(Element node) {
        var list = elements(node,"t"); var text = new StringBuilder();
        for (int i=0;i<list.getLength();i++) text.append(list.item(i).getTextContent());
        return text.toString();
    }

    private static String cellAddress(Element cell, int column, int row) {
        String address = cell.getAttribute("r").toUpperCase(Locale.ROOT);
        if (address.matches("[A-Z]{1,3}[1-9][0-9]{0,6}")) return address;
        // OOXML 可省略单元格坐标，按实际列序与源行号生成 A1 地址。
        StringBuilder letters = new StringBuilder();
        while (column > 0) {
            column--;
            letters.append((char) ('A' + column % 26));
            column /= 26;
        }
        return letters.reverse().append(row).toString();
    }

    private static Sheet xlsx(byte[] data) throws Exception {
        Map<String,byte[]> entries = new HashMap<>();
        int remaining = 8_000_000, count = 0;
        try (ZipInputStream zip = new ZipInputStream(new ByteArrayInputStream(data))) {
            for (ZipEntry e; (e = zip.getNextEntry()) != null;) {
                if (++count > 300) throw bad("工作簿包含过多附件。");
                byte[] part = zip.readNBytes(remaining+1);
                if ((remaining -= part.length) < 0) throw bad("工作簿解压后超过 8 MB。");
                if (e.getName().startsWith("xl/") && entries.put(e.getName(),part) != null) throw bad("工作簿部件重复。");
            }
        }
        Element wb = xml(entries,"xl/workbook.xml").getDocumentElement();
        Element first = (Element)elements(wb,"sheet").item(0);
        if (first == null) throw bad("工作簿没有工作表。");
        String rel = first.getAttributeNS("http://schemas.openxmlformats.org/officeDocument/2006/relationships","id");
        NodeList rels = elements(xml(entries,"xl/_rels/workbook.xml.rels").getDocumentElement(),"Relationship");
        String target = null;
        for (int i=0;i<rels.getLength();i++) {
            Element r=(Element)rels.item(i);
            if (r.getAttribute("Id").equals(rel) && r.getAttribute("Type").endsWith("/worksheet")) {
                URI uri = URI.create("/xl/workbook.xml").resolve(r.getAttribute("Target")).normalize();
                if (uri.isAbsolute() || !uri.getPath().startsWith("/xl/")) throw bad("工作表引用无效。");
                target = uri.getPath().substring(1);
            }
        }
        if (target == null) throw bad("无法定位首个工作表。");
        List<String> shared = new ArrayList<>();
        if (entries.containsKey("xl/sharedStrings.xml")) {
            NodeList list=elements(xml(entries,"xl/sharedStrings.xml").getDocumentElement(),"si");
            for (int i=0;i<list.getLength();i++) shared.add(strings((Element)list.item(i)));
        }
        List<Row> rows = new ArrayList<>();
        NodeList rowNodes = elements(xml(entries,target).getDocumentElement(),"row");
        for (int i=0;i<rowNodes.getLength();i++) {
            Element row=(Element)rowNodes.item(i);
            int number=row.hasAttribute("r") ? Integer.parseInt(row.getAttribute("r")) : i+1;
            var values=new ArrayList<String>(); NodeList cells=elements(row,"c");
            for (int j=0;j<cells.getLength();j++) {
                Element cell=(Element)cells.item(j);
                int column=0;
                for(char c:cell.getAttribute("r").toUpperCase(Locale.ROOT).toCharArray()) {
                    if(c<'A'||c>'Z') break;
                    column=column*26+c-'A'+1;
                    if(column>COLS) throw bad("第 " + number + " 行超过 80 列。");
                }
                if (column==0) column=values.size()+1;
                if (column>COLS) throw bad("第 " + number + " 行超过 80 列。");
                // 缓存可能为空或已过期。必须在读取缓存、跳过空行和选择映射列之前拒绝公式。
                if (elements(cell,"f").getLength() != 0) {
                    throw bad("工作表「" + first.getAttribute("name") + "」的 " + cellAddress(cell, column, number)
                            + " 含公式。请先重新计算，将首张工作表中的公式复制并选择性粘贴为纯值，再导入。");
                }
                while (values.size()<column) values.add("");
                Node value=elements(cell,"v").item(0);
                String val=value==null?"":value.getTextContent();
                if ("inlineStr".equals(cell.getAttribute("t"))) val=strings(cell);
                else if ("s".equals(cell.getAttribute("t"))) val=shared.get(Integer.parseInt(val));
                values.set(column-1,val);
            }
            if (values.stream().anyMatch(v->!v.isBlank())) rows.add(new Row(number,values));
            if (rows.size()>ROWS+1) throw bad("单次导入最多 500 行。");
        }
        return sheet(first.getAttribute("name"),rows);
    }
    static ObjectNode original(Sheet sheet, Row row) {
        var object=J.obj();
        for(int i=0;i<sheet.columns.size();i++) object.put(sheet.columns.get(i),i<row.values.size()?row.values.get(i):"");
        return object;
    }
}
