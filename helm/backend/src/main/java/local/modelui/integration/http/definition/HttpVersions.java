package local.modelui.integration.http.definition;

import com.fasterxml.jackson.databind.node.ObjectNode;
import java.sql.Connection;
import java.sql.SQLException;
import local.modelui.core.ApiError;
import local.modelui.core.J;
import local.modelui.persistence.Db;

/** 读取画布锁定的接口修订。credential 是凭据编号，明文只由执行端按来源校验后读取。 */
public final class HttpVersions {
    private HttpVersions() {}

    public static ApiError missing(){return new ApiError(404,"API_NOT_FOUND","接口不存在或已归档。");}

    public record Version(ObjectNode def,String credential) {}
    public static Version version(Connection c,String id,long revision) throws SQLException {
        var row=Db.one(c,"SELECT definition,credential FROM http_asset_versions WHERE id=? AND revision=?",id,revision);
        if(row==null)throw missing();
        return new Version((ObjectNode)J.parse(row.path("definition").asText()),row.path("credential").asText(null));
    }
}
