# Rate limiting zone — 20 req/s per IP, burst 40
limit_req_zone $binary_remote_addr zone=stockmcp_zone:10m rate=20r/s;

# Max 10 simultaneous connections per IP
limit_conn_zone $binary_remote_addr zone=stockmcp_conn:10m;

server {
    server_name stockmcp.alokbarnwal.com;

    limit_req zone=stockmcp_zone burst=40 nodelay;
    limit_req_status 429;

    limit_conn stockmcp_conn 10;
    limit_conn_status 429;

    # --- Hardening ---

    # Only allow GET and POST (MCP uses POST, health/OAuth use GET)
    if ($request_method !~ ^(GET|POST)$) {
        return 405;
    }

    # Block empty user-agents (lazy bots / scripts)
    if ($http_user_agent = "") {
        return 403;
    }

    # Limit request body to 1MB (MCP tool calls are tiny JSON)
    client_max_body_size 1m;

    # Hide nginx version
    server_tokens off;

    # Security headers
    add_header X-Content-Type-Options "nosniff" always;
    add_header X-Frame-Options "DENY" always;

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

    listen 443 ssl; # managed by Certbot
    ssl_certificate /etc/letsencrypt/live/stockmcp.alokbarnwal.com/fullchain.pem; # managed by Certbot
    ssl_certificate_key /etc/letsencrypt/live/stockmcp.alokbarnwal.com/privkey.pem; # managed by Certbot
    include /etc/letsencrypt/options-ssl-nginx.conf; # managed by Certbot
    ssl_dhparam /etc/letsencrypt/ssl-dhparams.pem; # managed by Certbot

}


server {
    if ($host = stockmcp.alokbarnwal.com) {
        return 301 https://$host$request_uri;
    } # managed by Certbot


    listen 80;
    server_name stockmcp.alokbarnwal.com;
    return 404; # managed by Certbot


}
