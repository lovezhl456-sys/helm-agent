package local.modelui.knowledge;

import com.fasterxml.jackson.databind.JsonNode;
import jakarta.servlet.http.HttpServletRequest;
import java.io.IOException;
import local.modelui.access.TeamAccess;
import local.modelui.core.ApiError;
import local.modelui.core.J;
import local.modelui.core.ServerSettings;
import local.modelui.knowledge.definition.RecallOptions;
import local.modelui.web.protocol.ApiSupport;
import org.springframework.http.ResponseEntity;
import org.springframework.web.bind.annotation.DeleteMapping;
import org.springframework.web.bind.annotation.ExceptionHandler;
import org.springframework.web.bind.annotation.GetMapping;
import org.springframework.web.bind.annotation.PathVariable;
import org.springframework.web.bind.annotation.PostMapping;
import org.springframework.web.bind.annotation.PutMapping;
import org.springframework.web.bind.annotation.RequestMapping;
import org.springframework.web.bind.annotation.RequestParam;
import org.springframework.web.bind.annotation.RestController;

@RestController
@RequestMapping(ServerSettings.PREFIX+"/knowledge-bases")
final class KnowledgeController {
    private final Knowledge knowledge;
    KnowledgeController(Knowledge knowledge){this.knowledge=knowledge;}
    @ExceptionHandler(ApiError.class) ResponseEntity<byte[]> error(ApiError e){return ApiSupport.json(e.status,J.obj("error",e.data()));}
    @GetMapping ResponseEntity<byte[]> list(@RequestParam(defaultValue="") String q){return ApiSupport.ok(TeamAccess.rows(knowledge.list(q),"knowledge"));}
    @PostMapping ResponseEntity<byte[]> create(HttpServletRequest r)throws IOException{
        return ApiSupport.json(201,knowledge.create(ApiSupport.body(r),r.getHeader("Idempotency-Key")));
    }
    @GetMapping("/{id}") ResponseEntity<byte[]> get(@PathVariable String id){return ApiSupport.ok(knowledge.get(id));}
    @GetMapping("/{id}/chunks") ResponseEntity<byte[]> chunks(@PathVariable String id,@RequestParam java.util.Map<String,String> query){
        return ApiSupport.ok(knowledge.page(id,query));
    }
    @GetMapping("/{id}/chunks/{chunk}") ResponseEntity<byte[]> detail(@PathVariable String id,@PathVariable String chunk){
        return ApiSupport.ok(knowledge.detail(id,chunk));
    }
    // 按当前库授予预览权限。文件内容不能把身份切换到另一个库。
    @PostMapping("/{id}/preview") ResponseEntity<byte[]> previewSheet(@PathVariable String id,HttpServletRequest r)throws IOException{
        var b=ApiSupport.body(r);
        if(!b.isObject()||b.has("libraryId")&&!id.equals(b.path("libraryId").asText()))throw ApiError.invalid("预览库与当前库不一致。");
        return ApiSupport.ok(knowledge.preview(((com.fasterxml.jackson.databind.node.ObjectNode)b).put("libraryId",id)));
    }
    @PostMapping("/{id}/import-preview") ResponseEntity<byte[]> previewImport(@PathVariable String id,HttpServletRequest r)throws IOException{
        return ApiSupport.ok(knowledge.importFile(id,ApiSupport.body(r),true,null));
    }
    @PostMapping("/{id}/import-review") ResponseEntity<byte[]> reviewImport(@PathVariable String id,HttpServletRequest r)throws IOException{
        return ApiSupport.ok(knowledge.importReview(id,ApiSupport.body(r),r.getHeader("Idempotency-Key")));
    }
    @GetMapping("/{id}/tags") ResponseEntity<byte[]> tags(@PathVariable String id){return ApiSupport.ok(knowledge.tagOptions(id));}
    @PostMapping("/{id}/index-preview") ResponseEntity<byte[]> indexPreview(@PathVariable String id,HttpServletRequest r)throws IOException{
        TeamAccess.require("view","knowledge",id);
        return ApiSupport.ok(knowledge.inspect(java.util.List.of(Knowledge.text(ApiSupport.body(r),"searchText",10520))));
    }
    @PutMapping("/{id}") ResponseEntity<byte[]> edit(@PathVariable String id,HttpServletRequest r)throws IOException{return ApiSupport.ok(knowledge.edit(id,ApiSupport.body(r),false));}
    @DeleteMapping("/{id}") ResponseEntity<byte[]> delete(@PathVariable String id,HttpServletRequest r)throws IOException{return ApiSupport.ok(knowledge.edit(id,ApiSupport.body(r),true));}
    @PostMapping("/preview") ResponseEntity<byte[]> preview(HttpServletRequest r)throws IOException{return ApiSupport.ok(knowledge.preview(ApiSupport.body(r)));}
    @PostMapping("/{id}/import") ResponseEntity<byte[]> importFile(@PathVariable String id,HttpServletRequest r)throws IOException{return ApiSupport.ok(knowledge.importFile(id,ApiSupport.body(r),false,r.getHeader("Idempotency-Key")));}
    @PostMapping("/{id}/faqs") ResponseEntity<byte[]> faq(@PathVariable String id,HttpServletRequest r)throws IOException{return ApiSupport.json(201,knowledge.addFaq(id,ApiSupport.body(r),r.getHeader("Idempotency-Key")));}
    @PutMapping("/{id}/chunks/{chunk}") ResponseEntity<byte[]> chunk(@PathVariable String id,@PathVariable String chunk,HttpServletRequest r)throws IOException{return ApiSupport.ok(knowledge.editChunk(id,chunk,ApiSupport.body(r)));}
    @PostMapping("/{id}/search") ResponseEntity<byte[]> search(@PathVariable String id,HttpServletRequest r)throws IOException{
        JsonNode b=ApiSupport.body(r);return ApiSupport.ok(knowledge.trial(id,Knowledge.text(b,"query",2000),b.has("topK")?RecallOptions.top(b.path("topK")):3,b.path("contentTags")));
    }
}
