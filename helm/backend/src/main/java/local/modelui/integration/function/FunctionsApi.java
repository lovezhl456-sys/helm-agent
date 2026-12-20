package local.modelui.integration.function;

import jakarta.servlet.http.HttpServletRequest;
import java.io.IOException;
import local.modelui.access.TeamAccess;
import local.modelui.core.ApiError;
import local.modelui.core.J;
import local.modelui.core.ServerSettings;
import local.modelui.web.protocol.ApiSupport;
import org.springframework.http.ResponseEntity;
import org.springframework.web.bind.annotation.ExceptionHandler;
import org.springframework.web.bind.annotation.GetMapping;
import org.springframework.web.bind.annotation.PathVariable;
import org.springframework.web.bind.annotation.PostMapping;
import org.springframework.web.bind.annotation.PutMapping;
import org.springframework.web.bind.annotation.RequestMapping;
import org.springframework.web.bind.annotation.RequestParam;
import org.springframework.web.bind.annotation.RestController;

@RestController
@RequestMapping(ServerSettings.PREFIX+"/functions")
final class FunctionsApi {
    private final Functions functions;
    FunctionsApi(Functions functions){this.functions=functions;}

    @GetMapping ResponseEntity<byte[]> list(){return ApiSupport.ok(TeamAccess.rows(functions.list(),"functions"));}
    // 管理页需要在运行时离线时维护草稿。默认探活仍严格核对隔离环境。
    @GetMapping("/runtime") ResponseEntity<byte[]> runtime(@RequestParam(name="describe", defaultValue="false") boolean describe){
        return ApiSupport.ok(describe ? FunctionsRuntime.environment() : FunctionsRuntime.checkEnvironment());
    }
    @GetMapping("/{id}") ResponseEntity<byte[]> get(@PathVariable String id){return ApiSupport.ok(functions.get(id));}
    @GetMapping("/{id}/versions/{version}") ResponseEntity<byte[]> version(@PathVariable String id,@PathVariable int version){return ApiSupport.ok(functions.version(id,version));}
    @PostMapping ResponseEntity<byte[]> create(HttpServletRequest request)throws IOException{return ApiSupport.json(201,functions.create(ApiSupport.body(request)));}
    @PutMapping("/{id}") ResponseEntity<byte[]> save(@PathVariable String id,HttpServletRequest request)throws IOException{return ApiSupport.ok(functions.save(id,ApiSupport.body(request)));}
    @PostMapping("/{id}/publish") ResponseEntity<byte[]> publish(@PathVariable String id,HttpServletRequest request)throws IOException{return ApiSupport.ok(functions.publish(id,ApiSupport.body(request)));}
    @PostMapping("/test") ResponseEntity<byte[]> test(HttpServletRequest request)throws IOException{return ApiSupport.ok(functions.test(ApiSupport.body(request)));}
    @PostMapping("/generate") ResponseEntity<byte[]> generate(HttpServletRequest request)throws IOException{return ApiSupport.ok(functions.generate(ApiSupport.body(request)));}
    @ExceptionHandler(ApiError.class) ResponseEntity<byte[]> error(ApiError e){return ApiSupport.json(e.status,J.obj("error",e.data()));}
}
