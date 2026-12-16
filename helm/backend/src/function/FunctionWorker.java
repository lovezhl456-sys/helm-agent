package local.modelui.function;

import java.nio.charset.StandardCharsets;
import jep.MainInterpreter;
import jep.SharedInterpreter;

/** 在受限 JVM 内读取一份请求，执行后退出。 */
public final class FunctionWorker {
    private static native boolean secure();

    public static void main(String[] args) throws Exception {
        if ("Linux".equals(System.getProperty("os.name"))) {
            System.load("/opt/function/guard.so");
            if (!secure()) throw new IllegalStateException("函数系统调用隔离无法启用。");
        }
        MainInterpreter.setJepLibraryPath(args[0]);
        String request = new String(System.in.readAllBytes(), StandardCharsets.UTF_8);
        try (var interpreter = new SharedInterpreter();
             var script = FunctionWorker.class.getResourceAsStream("/worker.py")) {
            interpreter.set("request_json", request);
            interpreter.exec(new String(script.readAllBytes(), StandardCharsets.UTF_8));
            String response = interpreter.getValue("reply_json", String.class);
            System.out.write(response.getBytes(StandardCharsets.UTF_8));
            System.out.flush();
        }
    }
}
