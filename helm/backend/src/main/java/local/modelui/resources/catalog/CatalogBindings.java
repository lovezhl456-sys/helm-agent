package local.modelui.resources.catalog;

import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.node.ObjectNode;
import java.sql.Connection;
import java.sql.SQLException;
import local.modelui.core.ApiError;

import static local.modelui.core.Checks.uuid;
import static local.modelui.persistence.Db.exec;
import static local.modelui.persistence.Db.one;

/** 分类校验与资源创建在同一事务中执行。各资源只依赖绑定规则。 */
public final class CatalogBindings {
    private CatalogBindings() {}

    public static ApiError conflict(String text){return new ApiError(409,"CATALOG_CONFLICT",text);}

    public static ObjectNode category(Connection c,String kind,String id)throws SQLException{
        var row=one(c,"SELECT * FROM catalog_categories WHERE kind=? AND id=?",kind,uuid(id));
        if(row==null)throw conflict("分类已移除或属于其他目录，请重新选择。");
        return row;
    }
    // 与新资源一起写入，分类已失效时回滚本次创建及随之生成的主图。
    public static void onCreate(Connection c,String kind,String key,JsonNode body)throws SQLException{
        if(!body.has("categoryId"))return;
        if(!body.path("categoryId").isTextual())throw ApiError.invalid("请选择有效的分类。");
        String to=body.path("categoryId").asText();
        if(to.isEmpty())return;
        String target=uuid(to);
        category(c,kind,target);
        exec(c,"INSERT INTO catalog_bindings(kind,resource_id,category_id) VALUES(?,?,?)",kind,key,target);
    }
}
