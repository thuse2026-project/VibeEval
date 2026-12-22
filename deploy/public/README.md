# 课程展示入口

这里的配置独立于原有 Compose 和 SSH 展示。仅生成配置不会修改主机。以下均为获准后的上线步骤，示例地址不可用于正式部署。

## 选入口

- 只有 8000 至 8100 端口时，先确认分配给本组且未被占用的端口，例如 TCP 8043。只需要一个 HTTPS 端口，页面、接口、事件流和 WSS 同源。若课程方已有可信 HTTPS 反代，优先使用其专属主机名和根路径，确认转发 WebSocket 及长连接，终端来源必须填写浏览器看到的完整来源。不要把裸 HTTP 的考试服务直接暴露到公网。
- 直接用 https://公网IP:8043 时，仍需匹配该 IP 的可信证书及续签渠道。只有高端口不能自行用 HTTP-01 或 TLS-ALPN-01 验证公网 IP。可以由管理员提供证书，也可在有学校子域名和 DNS 授权时用 DNS-01 申请该主机名的证书，改用 https://学校子域名:8043。不要让老师跳过证书警告。
- 若允许 TCP 80，使用下方 IP 证书方案。HTTPS 可用 8043 或 443，后者网址不用写端口。80 仅供验证、续签和跳转。公网只开放获准的入口，绝不开放 18120、数据库和沙箱端口。

## 生成和安装

从本目录运行。替换示例主机和端口。生成器只打印结果，无网络和部署操作。

```sh
HOST=192.0.2.10
PORT=8043
python3 render.py https "$HOST" --port "$PORT"
python3 render.py origin "$HOST" --port "$PORT"
# 仅当 TCP 80 获准且可用
python3 render.py http "$HOST" --port "$PORT"
```

1. 使用独立、获批的站点。先确认无其他服务或默认站点冲突。若为裸 IP，确保此端口在不发送 SNI 时也返回该 IP 的证书。只安装渲染结果到 Nginx 的 http 上下文（如 conf.d 下的专属文件），不要把模板目录整包加载。每次先 nginx -t 再平滑重载。若由学校网关负责 TLS，不要叠加本方案的公网监听，应由管理员配置等价的路径限制、来源传递和安全 Cookie。
2. 已有可信证书时只装 HTTPS 部分，替换其中的证书及私钥路径，沿用提供方续签机制。没有证书且获准使用 80 时，先创建可供 Nginx 读取的 /var/lib/vibeeval-acme，单独启用 HTTP 部分，确认公网可访问验证目录。在管理员控制的终端使用 Certbot 5.4+ 申请，先测试后签发。以下仅适用于 HOST 为公网 IPv4。

```sh
certbot certonly --dry-run --preferred-profile shortlived --webroot -w /var/lib/vibeeval-acme --ip-address "$HOST" --cert-name vibeeval-ip
certbot certonly --preferred-profile shortlived --webroot -w /var/lib/vibeeval-acme --ip-address "$HOST" --cert-name vibeeval-ip
```

核对签发路径后启用 HTTPS 部分。将 renew-hook.sh 作为 root 所有、可执行的部署钩子放到 /etc/letsencrypt/renewal-hooks/deploy/。核实 Nginx 和 systemctl 的路径，确保 Certbot 续签定时器已启用，运行 certbot renew --cert-name vibeeval-ip --dry-run --run-deploy-hooks，监测证书到期时间。IP 证书有效期很短，需持续保留验证路径。[证书说明](https://letsencrypt.org/2026/03/11/shorter-certs-certbot)和[验证方式](https://letsencrypt.org/docs/challenge-types/)。

## 应用进程

在 frontend 目录以 `VITE_R2_PUBLIC=true npm run build` 构建公网版本，隐藏本入口未开放的一期管理跳转。普通本地构建保留原有一期入口。

使用包含本次前端构建和 examples.datasette_preview 的已验收版本。先在独立目录、本地端口和隔离数据上验证。模板沿用交接的 ubuntu 账号和工作目录，正式安装前请管理员复核执行权限。不要直接替换共享服务。

- 将 vibeeval-r2@.service 放入 /etc/systemd/system/，将 run-r2.sh 放入 /etc/vibeeval/ 并设为 root 所有、可执行。分别准备仅 root 可读的 api.env 和 maintain.env，保存在 /etc/vibeeval/，不提交密钥或实际环境文件。
- 每份文件分别填写 VE_WORKDIR（对应发布根目录）、VE_PYTHON（解释器绝对路径）、VE_LAUNCHER（该进程实际使用的受信启动器绝对路径）。启动器必须支持 Python 的 -m 参数，核实其工作目录、环境覆盖顺序、原数据库、题库、私人资源绑定及旧版别名。api.env 另加生成的 VE_PUBLIC_ORIGIN 行，不含尾斜杠。启动器必须保留 COOKIE_SECURE=true 和 SANDBOX_TERMINAL_ORIGINS 的精确 HTTPS 来源。若切换到 HTTPS，旧 HTTP 隧道的 Cookie 和终端来源需随回滚恢复。
- 维护进程须复用交接中限定房间范围的 preview_maintenance.py，不能替代为全库任务。未取得和审核该模块时保留原维护服务，不启用新维护实例。不要同时运行两份维护程序，评分 worker 也不由本模板启动。
- 先记录原服务启动参数、版本和账户数据基线，核实备份。确认无进行中的考试后单实例切换。执行 systemctl daemon-reload，按已确认切换的实例分别 enable --now vibeeval-r2@api 和 vibeeval-r2@maintain。确认监听仅为 127.0.0.1:18120。应用异常退出后自动重启，数据库和沙箱依赖、主机重启恢复需在获准后另测。

## 验收和回退

本地 Linux 安装 nginx、openssl 和 Python 3.10+ 后运行 python3 check_local.py。仅使用临时自签证书、回环地址、随机端口和模拟后端，不签发真实证书。可用 NGINX_BIN 指定可执行文件。

上线前在外网核验可信证书、根路径身份选择、原账号和题库、测试房间凭证、考生恢复、真实 WSS 终端、交卷、阅卷、历史答卷、续签及重启恢复。失败时先撤下本站公网入口，停止此次新启用的实例，恢复旧启动器、环境和原 SSH 入口。按账户核对数据，不用旧备份覆盖新答卷。
