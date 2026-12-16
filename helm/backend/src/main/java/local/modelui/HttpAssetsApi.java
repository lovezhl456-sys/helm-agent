package local.modelui;

import jakarta.servlet.http.HttpServletRequest;
import java.io.IOException;
import java.util.UUID;
import org.springframework.http.ResponseEntity;
import org.springframework.web.bind.annotation.*;

@RestController
@RequestMapping(Application.PREFIX+"/http-apis")
final class HttpAssetsApi {
    private final HttpAssets assets;
    HttpAssetsApi(HttpAssets assets){this.assets=assets;}
    @ExceptionHandler(ApiError.class) ResponseEntity<byte[]> error(ApiError e){return Api.json(e.status,J.obj("error",e.data()));}
    @GetMapping ResponseEntity<byte[]> list(@RequestParam(defaultValue="")String q){return Api.ok(TeamAccess.rows(assets.list(q),"apis"));}
    @GetMapping("/{id}") ResponseEntity<byte[]> get(@PathVariable String id){return Api.ok(assets.get(id));}
    @GetMapping("/{id}/versions/{revision}") ResponseEntity<byte[]> version(@PathVariable String id,@PathVariable long revision){
        return Api.ok(assets.revision(id,revision));
    }
    @PostMapping ResponseEntity<byte[]> create(HttpServletRequest r)throws IOException{
        var b=Api.body(r);
        return Api.json(201,assets.save(b.path("id").asText(UUID.randomUUID().toString()),b,true));
    }
    @PutMapping("/{id}") ResponseEntity<byte[]> update(@PathVariable String id,HttpServletRequest r)throws IOException{return Api.ok(assets.save(id,Api.body(r),false));}
    @DeleteMapping("/{id}") ResponseEntity<byte[]> archive(@PathVariable String id,HttpServletRequest r)throws IOException{return Api.ok(assets.archive(id,Api.body(r)));}
    @PostMapping("/{id}/debug") ResponseEntity<byte[]> debug(@PathVariable String id,HttpServletRequest r)throws IOException{return Api.ok(assets.debug(id,Api.body(r)));}
}
