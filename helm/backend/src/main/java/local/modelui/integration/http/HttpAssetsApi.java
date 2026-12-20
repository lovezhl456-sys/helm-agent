package local.modelui.integration.http;

import jakarta.servlet.http.HttpServletRequest;
import java.io.IOException;
import java.util.UUID;
import local.modelui.access.TeamAccess;
import local.modelui.core.ApiError;
import local.modelui.core.J;
import local.modelui.core.ServerSettings;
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
@RequestMapping(ServerSettings.PREFIX+"/http-apis")
final class HttpAssetsApi {
    private final HttpAssets assets;
    HttpAssetsApi(HttpAssets assets){this.assets=assets;}
    @ExceptionHandler(ApiError.class) ResponseEntity<byte[]> error(ApiError e){return ApiSupport.json(e.status,J.obj("error",e.data()));}
    @GetMapping ResponseEntity<byte[]> list(@RequestParam(defaultValue="")String q){return ApiSupport.ok(TeamAccess.rows(assets.list(q),"apis"));}
    @GetMapping("/{id}") ResponseEntity<byte[]> get(@PathVariable String id){return ApiSupport.ok(assets.get(id));}
    @GetMapping("/{id}/versions/{revision}") ResponseEntity<byte[]> version(@PathVariable String id,@PathVariable long revision){
        return ApiSupport.ok(assets.revision(id,revision));
    }
    @PostMapping ResponseEntity<byte[]> create(HttpServletRequest r)throws IOException{
        var b=ApiSupport.body(r);
        return ApiSupport.json(201,assets.save(b.path("id").asText(UUID.randomUUID().toString()),b,true));
    }
    @PutMapping("/{id}") ResponseEntity<byte[]> update(@PathVariable String id,HttpServletRequest r)throws IOException{return ApiSupport.ok(assets.save(id,ApiSupport.body(r),false));}
    @DeleteMapping("/{id}") ResponseEntity<byte[]> archive(@PathVariable String id,HttpServletRequest r)throws IOException{return ApiSupport.ok(assets.archive(id,ApiSupport.body(r)));}
    @PostMapping("/{id}/debug") ResponseEntity<byte[]> debug(@PathVariable String id,HttpServletRequest r)throws IOException{return ApiSupport.ok(assets.debug(id,ApiSupport.body(r)));}
}
