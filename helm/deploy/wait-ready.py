"""在本机回环网关等待指定读写角色，不访问代理或打印服务凭据。"""
import argparse
import http.client
import json
import os
import sys
import time


def ready(port, role, timeout):
    limit = time.monotonic() + timeout
    reason = "尚无响应"
    while time.monotonic() < limit:
        conn = http.client.HTTPConnection("127.0.0.1", port, timeout=min(3, max(.1, limit-time.monotonic())))
        try:
            conn.request("GET", "/api/model-ui/v1/health", headers={"Cache-Control":"no-store"})
            response = conn.getresponse()
            if response.status == 200:
                data = json.loads(response.read(1024 * 1024))
                protected = data.get("status") == "protected" and data.get("capabilities",{}).get("team") is True
                mysql = data.get("database") == "mysql"
                if data.get("readReady") is True and data.get("writeReady") is (role=="serving") and (mysql or protected):
                    print("读写已就绪" if role=="serving" else "只读核验已就绪",
                          "· 需要团队登录" if protected else "· 单人工作区", "· 端口",port)
                    return
                reason = "读写角色或数据库类型不匹配"
            else:
                reason = "HTTP "+str(response.status)
        except (OSError,http.client.HTTPException,ValueError):
            reason = "尚未收到可识别的健康响应"
        finally:
            conn.close()
        time.sleep(max(0,min(1, limit-time.monotonic())))
    sys.exit("未达到预期状态，保持当前接管阶段。"+reason+"。请检查 docker compose ps -a 和迁移日志。")


if __name__=="__main__":
    ap=argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--port",type=int,default=os.environ.get("HELM_PORT","18080"))
    ap.add_argument("--role",choices=("serving","verify"),default=os.environ.get("HELM_DB_ROLE","serving"))
    ap.add_argument("--timeout",type=int,default=90)
    args=ap.parse_args()
    if not 1<=args.port<=65535 or not 1<=args.timeout<=3600 or args.role not in ("serving","verify"):
        ap.error("端口、角色或等待时间无效")
    ready(args.port,args.role,args.timeout)
