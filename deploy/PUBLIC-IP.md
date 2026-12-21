# VibeEval R2 的固定 IP 入口

目标为 https://公网IPv4/ 。浏览器默认使用 443。访客无需 SSH、端口转发或服务器密钥。考生使用入场凭证，考官从右上角登录。仅在管理方批准的固定公网 IP 上操作。不要把共享联测服务器的内部监听端口、数据库或 Docker 接口直接开放。

## 先核对现有 R2

以下操作在服务器项目根目录执行。保留现有数据库、题目镜像、工作区、评分和维护进程，普通 compose.yml 不能替代 R2。确认本机端口提供 examples.datasette_preview:create_preview，18085 仅为示例。更新同一版本的前后端，确保 backend/app/admin 下的 booking_catalogue.json 和 campus_catalogue.json 均随服务发布。保留原环境变量，配置 COOKIE_SECURE=true 和 SANDBOX_TERMINAL_ORIGINS=https://实际公网IPv4（无末尾斜杠）。使用独立考官账号，停用演示账号和旧测试凭证，密钥仅保存在服务端。维护期间避免中断正在考试的用户。

```sh
(cd frontend && npm ci && VITE_QUESTION_AUTHORING_PATH=/admin/r2/authoring npm run build)
```

已有容器或系统服务时复用启动方式，持久设置自动重启并在维护窗口重建。若是手工启动，在服务器上适配 deploy/vibeeval-r2.service 的用户、安装路径、虚拟环境和端口。将原环境存入仅服务管理员可读的 /etc/vibeeval/r2.env。维护任务若没有独立托管进程，配套使用 deploy/vibeeval-maintain.service，同步修改其用户和路径。每项只运行一份，原有评分后台同样须保持运行。

```sh
sudo install -m 644 deploy/vibeeval-r2.service /etc/systemd/system/
sudo systemctl daemon-reload
sudo systemctl enable --now vibeeval-r2
# 仅在没有其他维护进程时执行以下三行
sudo install -m 644 deploy/vibeeval-maintain.service /etc/systemd/system/
sudo systemctl daemon-reload
sudo systemctl enable --now vibeeval-maintain
curl -fsSL http://127.0.0.1:18085/entry?mode=r2
```

## 首次签发与启用 HTTPS

使用 Linux、Nginx 和支持 --ip-address、--preferred-profile shortlived 及 webroot 的新版 Certbot。安装后用 certbot --help all 核对。操作前确认云防火墙与主机允许 80 和 443，且该 IP 的默认 TLS 站点由本项目管理。IP 访问可能没有 SNI，共享 443 上存在其他默认证书时应由管理员分配独立 IP。不要覆盖已有站点。配置将占用 IPv4 的 443 默认站点。以下使用 Bash 和全新的站点文件，Nginx 的 http 块应加载 conf.d/*.conf。

```sh
set -eu
read -r -p '公网 IPv4: ' IP
read -r -p '本机 R2 端口: ' PORT
SITE=/etc/nginx/conf.d/vibeeval-ip.conf
test ! -e "$SITE"
sudo install -d -m 755 /var/www/vibeeval-acme
TMP=$(mktemp)
python3 deploy/public_ip.py "$IP" "$PORT" --challenge-only > "$TMP"
sudo install -m 644 "$TMP" "$SITE"
sudo nginx -t
sudo systemctl reload nginx
sudo certbot certonly --webroot -w /var/www/vibeeval-acme --ip-address "$IP" --cert-name vibeeval-ip --preferred-profile shortlived
python3 deploy/public_ip.py "$IP" "$PORT" > "$TMP"
sudo install -m 644 "$TMP" "$SITE"
sudo nginx -t
sudo systemctl reload nginx
sudo systemctl enable nginx
sudo install -d /etc/letsencrypt/renewal-hooks/deploy
printf '%s\n' '#!/bin/sh' 'nginx -t && systemctl reload nginx' | sudo tee /etc/letsencrypt/renewal-hooks/deploy/vibeeval-nginx >/dev/null
sudo chmod 755 /etc/letsencrypt/renewal-hooks/deploy/vibeeval-nginx
sudo systemctl list-timers --all | grep certbot || echo "请核实续期计划"
sudo certbot renew --cert-name vibeeval-ip --dry-run
curl -fsSL "https://$IP/"
curl -fsS "https://$IP/vibeeval-icon.png" -o /dev/null
```

IP 证书有效期短，确保安装方式对应的续期计时器每日运行至少两次（Debian 包可用 sudo systemctl enable --now certbot.timer），始终保留 80 的验证路径，监控续期失败。勿跳过浏览器证书验证。参考 [Certbot 使用手册](https://eff-certbot.readthedocs.io/en/stable/using.html)。

## 对外验收与回退

断开 SSH，从手机移动网络访问 HTTPS 根路径，检查证书、考官登录和考生凭证。用测试考场核对终端连接、Agent 流式响应、刷新恢复和交卷。无考试时验证服务重启及开机恢复。通过后才分享地址。若失败，将本次新建的站点文件改为 .disabled 后缀，nginx -t 通过后 reload，恢复原应用环境与内部访问方式，保留数据和考试快照。
