# Rate limiting zone — 20 req/s per IP, burst 40
limit_req_zone $binary_remote_addr zone=stockmcp_zone:10m rate=20r/s;

server {
    listen 80;
    server_name stockmcp.alokbarnwal.com;

    limit_req zone=stockmcp_zone burst=40 nodelay;
    limit_req_status 429;

    location / {
        proxy_pass http://localhost:8089;
        proxy_http_version 1.1;
        proxy_set_header Host $host;
        proxy_set_header X-Real-IP $remote_addr;
        proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;
        proxy_set_header X-Forwarded-Proto $scheme;
        proxy_read_timeout 30s;
        proxy_connect_timeout 10s;
        proxy_buffering off;
        proxy_set_header Connection "";
        proxy_cache off;
    }
}
