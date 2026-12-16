package local.modelui;

import jakarta.servlet.http.HttpServletRequest;
import java.io.IOException;
import org.springframework.http.ResponseEntity;
import org.springframework.web.bind.annotation.*;

@RestController
@RequestMapping(Application.PREFIX+"/functions")
final class FunctionsApi {
    private final Functions functions;
    FunctionsApi(Functions functions){this.functions=functions;}

    @GetMapping ResponseEntity<byte[]> list(){return Api.ok(TeamAccess.rows(functions.list(),"functions"));}
    // 管理页需要在运行时离线时维护草稿。默认探活仍严格核对隔离环境。
    @GetMapping("/runtime") ResponseEntity<byte[]> runtime(@RequestParam(name="describe", defaultValue="false") boolean describe){
        return Api.ok(describe ? FunctionsRuntime.environment() : FunctionsRuntime.checkEnvironment());
    }
    @GetMapping("/{id}") ResponseEntity<byte[]> get(@PathVariable String id){return Api.ok(functions.get(id));}
    @GetMapping("/{id}/versions/{version}") ResponseEntity<byte[]> version(@PathVariable String id,@PathVariable int version){return Api.ok(functions.version(id,version));}
    @PostMapping ResponseEntity<byte[]> create(HttpServletRequest request)throws IOException{return Api.json(201,functions.create(Api.body(request)));}
    @PutMapping("/{id}") ResponseEntity<byte[]> save(@PathVariable String id,HttpServletRequest request)throws IOException{return Api.ok(functions.save(id,Api.body(request)));}
    @PostMapping("/{id}/publish") ResponseEntity<byte[]> publish(@PathVariable String id,HttpServletRequest request)throws IOException{return Api.ok(functions.publish(id,Api.body(request)));}
    @PostMapping("/test") ResponseEntity<byte[]> test(HttpServletRequest request)throws IOException{return Api.ok(functions.test(Api.body(request)));}
    @PostMapping("/generate") ResponseEntity<byte[]> generate(HttpServletRequest request)throws IOException{return Api.ok(functions.generate(Api.body(request)));}
    @ExceptionHandler(ApiError.class) ResponseEntity<byte[]> error(ApiError e){return Api.json(e.status,J.obj("error",e.data()));}
}
