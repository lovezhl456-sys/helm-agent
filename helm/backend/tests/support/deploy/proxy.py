"""双层网关的外层反向代理配置。"""


def outer():
    return """
server {
    listen 8080;
    server_name _;
    client_max_body_size 2m;
    location ~ ^/(practice/model-ui(/|$)|api/model-ui/v1/) {
        proxy_pass http://inner:8080;
        proxy_http_version 1.1;
        proxy_set_header Host $http_host;
        proxy_set_header Origin $http_origin;
        proxy_set_header Connection "";
        proxy_set_header Last-Event-ID $http_last_event_id;
        proxy_buffering off;
        proxy_cache off;
        proxy_next_upstream off;
        proxy_read_timeout 180s;
        proxy_pass_header X-Accel-Buffering;
        gzip off;
    }
    location = /neighbor/ { return 200 'neighbor-ok'; }
    location / { return 404; }
}
"""
