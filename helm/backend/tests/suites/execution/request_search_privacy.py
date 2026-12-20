"""用编译后的 Java 规则核对快速路径和直接运行原脱敏正则的逐字结果。"""
from tests.paths import BACKEND as ROOT
from pathlib import Path
import subprocess
import tempfile
import zipfile

CHECK = r"""
package local.modelui.access;

import java.util.*;
import java.util.regex.Pattern;

final class RequestSearchPrivacy {
    private static Pattern pattern(String name) throws Exception {
        var field=QualityEvidencePolicy.class.getDeclaredField(name);
        field.setAccessible(true);
        return (Pattern)field.get(null);
    }
    public static void main(String[] args) throws Exception {
        Pattern key=pattern("KEY_VALUE"),token=pattern("BEARER");
        String[] kinds={"authorization","API-KEY","api_key","client-secret","PASSWORD","token",
            "secret","cookie","UsEr_id","beaRer","Sk-0123456789Ab","before","𝒮k-0123456789Ab",
            "ſk-0123456789Ab","ｓｋ-0123456789Ab","Ｂearer","Bearer","sk-0123456789","sK-_-abcdefghijkl"};
        String[] spaces={" ","\t","\r","\n","\u000b","\f","\u3000","\u00a0","\u2028","\u0085","\u200b",""};
        String[] contexts={"", "中文", " 文档 ", "🧭", "🙂!","𝒮", "_", "A1024", "\n\n","=","：","\u0308"," — ","'", "密码:"};
        String[] separators={"", " ", " :", " : ", " = ", "='", "=", "\":\"", "：","＝"};
        int count=0;
        for(String prefix:contexts)for(String name:kinds)for(String space:spaces)for(String sep:separators){
            String text=prefix+name+space+sep+"FIxtureMark-A1},;?cookie|"+prefix;
            String before=token.matcher(key.matcher(text).replaceAll("$1[隐藏]")).replaceAll("[隐藏]");
            if(!before.equals(QualityEvidencePolicy.clean(text)))throw new AssertionError("差异样本 "+count);
            count++;
        }
        if(QualityEvidencePolicy.clean(null)!=null)throw new AssertionError("null");
        System.out.println(count+" 组脱敏快速路径与原规则一致");
    }
}
"""


def run():
    jdk = ROOT / "target/java-toolchain/jdk/bin"
    with tempfile.TemporaryDirectory(prefix="request-search-") as tmp:
        script = Path(tmp) / "RequestSearchPrivacy.java"
        script.write_text(CHECK, encoding="utf-8")
        with zipfile.ZipFile(ROOT / "target/model-ui-service.jar") as jar:
            for name in jar.namelist():
                if (name.startswith("BOOT-INF/lib/jackson-") and name.endswith(".jar")) or (
                    name.startswith("BOOT-INF/classes/local/modelui/") and name.endswith(".class")
                ):
                    jar.extract(name, tmp)
        cp = f"{tmp}/BOOT-INF/classes:{tmp}/BOOT-INF/lib/*:{tmp}"
        javac = str(jdk / "javac") if (jdk / "javac").is_file() else "javac"
        java = str(jdk / "java") if (jdk / "java").is_file() else "java"
        subprocess.run([javac,"-encoding","UTF-8","-cp",cp,"-d",tmp,script],check=True)
        subprocess.run([java,"-cp",cp,"local.modelui.access.RequestSearchPrivacy"],check=True)


if __name__=="__main__":
    run()
