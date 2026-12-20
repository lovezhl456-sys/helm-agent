package local.modelui.persistence;

import com.fasterxml.jackson.databind.node.ArrayNode;
import java.sql.Connection;
import java.sql.SQLException;
import java.util.ArrayList;
import java.util.Collections;
import java.util.List;
import java.util.Map;
import local.modelui.core.ApiError;

import static local.modelui.core.Checks.number;
import static local.modelui.persistence.Db.all;

/** 构造 SQL 时按追加顺序收集定位参数，名称和表达式只能来自服务端。 */
public final class SqlQuery {
    private final StringBuilder sql = new StringBuilder();
    private final List<Object> args = new ArrayList<>();

    public SqlQuery(String start) {
        sql.append(start);
    }

    public void add(String text, Object... values) {
        sql.append(text);
        Collections.addAll(args, values);
    }

    public void filter(String column, Object value) {
        if (value != null) add(" AND " + column + "=?", value);
    }

    public void bind(Object... values) {
        Collections.addAll(args, values);
    }

    public void prepend(String prefix) {
        sql.insert(0, prefix);
    }

    public String sql() {
        return sql.toString();
    }

    public Object[] parameters() {
        return args.toArray();
    }

    public List<Object> arguments() {
        return Collections.unmodifiableList(args);
    }

    public void dateRange(Map<String, String> filters, String column) {
        Long from = number(filters.get("from"));
        Long to = number(filters.get("to"));
        if (from != null && to != null && from >= to) throw ApiError.invalid("日期范围无效。");
        if (from != null) add(" AND " + column + ">=?", from);
        if (to != null) add(" AND " + column + "<?", to);
    }

    public ArrayNode fetch(Connection c) throws SQLException {
        return all(c, sql.toString(), args.toArray());
    }
}
