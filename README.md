# LTX 每日签到

单账号的签到服务和记录控制台，使用 Python、SQLite、Nginx 与 systemd。控制台支持按日期和结果查看记录、展开同日的多次检查、查看会话状态、管理代理订阅及修改访问密码。

## 运行规则

- 每天北京时间 09:15 查询账号和签到状态。当天未签到时提交一次，并再次确认结果。临时故障每隔 30 分钟重试，6 小时内最多启动 3 次。
- 每天北京时间 08:25、16:25 检查会话。验证到期前 24 小时内或最近一次签到失败后，使用隔离浏览器访问原站。网站自行通过验证并签发有效期更长的会话后，服务核对绑定账号并更新加密凭据。
- 需要本人完成验证时保留原会话，控制台显示检查结果。登录失效时需重新登录。仅限获准使用的账号，请遵守网站规则。
- 记录时间是服务器检查时间。月历和本月签到天数来自本地历史，累计签到次数和贡献值来自网站。
- 控制台使用独立的密码与登录会话。改密需要当前密码，修改后其他设备的会话失效。

## 代理订阅

在控制台的「代理订阅」中粘贴 HTTPS 订阅链接并选择「保存并启用」。支持纯文本或 Base64 编码的 VLESS 链接列表，传输方式为 WebSocket 和 TLS。订阅地址须直接返回内容，最多 2 MB、512 个可用节点。控制台显示节点名称、刷新时间和最近一次连通测试时间，链接仅可替换。

- 新订阅默认测试首个符合格式要求的节点。选择其他节点后点击「切换」。服务先通过候选节点与原站建立 TLS 连接，证书验证通过后启用。下载或验证失败时保留原配置。
- 服务每 24 小时重新拉取订阅，按节点名称匹配当前选择。自动刷新失败时每小时重试，也可手动刷新。
- 签到和会话核验只连接本机的 HTTP 代理。续期浏览器在独立的无外网容器中运行，通过 Unix 套接字连接该代理。代理仅转发网站和验证域名的 HTTPS 请求，代理不可用时请求失败。
- 代理服务从服务器直接获取订阅，连接节点。链接和节点凭据加密保存在 `/var/lib/ltxlib-proxy/subscription.enc`，密钥由 systemd 加载。

## 安装

以下命令在使用 systemd 的 Ubuntu 26.04 上执行。服务端需要 Python 3.14、Requests、Cryptography、Flask、Gunicorn、Docker、Git、socat、Xray 和 Nginx。需要已配置的域名及 HTTPS 证书。使用管理员账号，在仓库根目录运行。请先下载并校验适用于服务器架构的 [Xray v26.12.22](https://github.com/XTLS/Xray-core/releases/tag/v26.12.22)，将解压后的可执行文件放在 `/tmp/xray`。

```sh
apt-get install -y python3-requests python3-cryptography python3-flask gunicorn nginx git curl socat
useradd --system --user-group --home-dir /nonexistent --shell /usr/sbin/nologin ltx-checkin
useradd --system --user-group --home-dir /nonexistent --shell /usr/sbin/nologin ltx-console
useradd --system --user-group --home-dir /nonexistent --shell /usr/sbin/nologin ltx-proxy
install -d /etc/ltxlib-checkin /opt/ltxlib-checkin/releases/initial
cp -R checkin.py console.py web /opt/ltxlib-checkin/releases/initial/
ln -s initial /opt/ltxlib-checkin/releases/current
install -d -m 700 -o ltx-console -g ltx-console /var/lib/ltxlib-console
install -d -m 700 /etc/credstore.encrypted
install -m 755 /tmp/xray /usr/local/libexec/ltxlib-xray
install -m 755 deploy/proxy.py /usr/local/libexec/ltxlib-proxy
python3 -c 'from cryptography.fernet import Fernet; import sys; sys.stdout.buffer.write(Fernet.generate_key())' |
    systemd-creds encrypt --with-key=host --name=proxy-key - /etc/credstore.encrypted/ltxlib-proxy-key
install -m 700 deploy/ltxlib-import /usr/local/sbin/
install -m 700 deploy/auto-renew.py /usr/local/libexec/ltxlib-auto-renew
install -m 644 deploy/ltxlib-*.service deploy/ltxlib-*.timer /etc/systemd/system/
docker build -t local/ltxlib-session:2 deploy/browser
systemctl daemon-reload
```

将示例域名替换为自己的域名。Nginx 模板使用 Certbot 的证书路径和 TLS 配置。控制台只在本机监听 `127.0.0.1:18748`。

```sh
set -eo pipefail
domain=checkin.example.org
printf '%s\n' "$domain" >/etc/ltxlib-checkin/domain
sed "s/__DOMAIN__/$domain/g" deploy/nginx.conf.in >/etc/nginx/conf.d/ltxlib.conf
sed "s/__DOMAIN__/$domain/g" deploy/ltx-cert-renew >/etc/letsencrypt/renewal-hooks/deploy/ltx-cert-renew
chmod 755 /etc/letsencrypt/renewal-hooks/deploy/ltx-cert-renew
nginx -t && systemctl reload nginx
python3 -c 'import json,secrets,sys; print(json.dumps(dict(domain=sys.argv[1],key=secrets.token_urlsafe(48))))' "$domain" |
    systemd-creds encrypt --with-key=host --name=console - /etc/credstore.encrypted/ltxlib-console
systemd-ask-password '设置控制台密码（12 至 128 个字符）' |
    runuser -u ltx-console -- env STATE_DIRECTORY=/var/lib/ltxlib-console \
    python3 -I /opt/ltxlib-checkin/releases/current/console.py --init-password
systemctl enable --now ltxlib-proxy.service ltxlib-console.service
```

登录控制台，配置代理订阅，确认节点连通测试通过。

### 绑定账号

在浏览器中完成网站验证和登录。以 `ltx_u=值; ltx_pass=值` 的格式在隐藏的输入提示中提供这两个站点凭据。账号首次绑定后，其他账号的会话会被拒绝。请勿把凭据放入命令参数、代码、GitHub Secrets 或日志。

```sh
set -eo pipefail
systemd-ask-password '输入网站会话' |
    systemd-creds encrypt --with-key=host --name=session - /etc/credstore.encrypted/ltxlib-checkin
systemd-creds decrypt --name=session /etc/credstore.encrypted/ltxlib-checkin - |
    python3 -I /opt/ltxlib-checkin/releases/current/checkin.py --bind
systemctl start ltxlib-checkin.service ltxlib-renew.service
systemctl enable --now ltxlib-checkin.timer ltxlib-renew.timer
```

如网站要求本人重新验证，完成验证后执行 `systemd-ask-password '输入网站会话' | /usr/local/sbin/ltxlib-import`。脚本先校验账号，再更新凭据并检查当日状态。macOS 用户也可手动使用 `deploy/ltxlib-renew` 导入剪贴板中的 Netscape 格式 Cookie，SSH 主机由 `LTX_SSH_HOST` 指定，默认是 `ltx-host`。

### GitHub Actions

工作流检查 `master` 的应用语法，通过 SSH 请求服务器部署该提交。服务器只接受指定公开仓库的 `master` 最新提交。发布内容为 `checkin.py`、`console.py` 与 `web/`。服务文件、部署脚本和浏览器镜像单独安装。切换后检查 HTTPS 首页、记录接口访问限制及定时器状态，检查失败时切回上一版。

1. 创建系统用户 `ltx-deploy`，使用 Bash，主目录为 `/var/lib/ltx-deploy`。该用户需要对 `/opt/ltxlib-checkin/releases` 和 `/var/lib/ltx-deploy/source.git` 有写权限。使用 `git init --bare -b master` 初始化后者。
2. 把 `所有者/仓库名` 写入 `/etc/ltxlib-checkin/repository`。把 `deploy/release` 安装为由管理员拥有、权限为 `0755` 的 `/usr/local/libexec/ltxlib-release`。仅授权部署用户免密运行 `sudo /usr/bin/systemctl restart ltxlib-console.service`。
3. 在服务器端为这个项目配置独立的 SSH 公钥。使用 `restrict,command="/usr/local/libexec/ltxlib-release"` 前缀，公钥文件由管理员维护。
4. 在 GitHub 创建仅限 `master` 分支的 `production` 环境，设置 `DEPLOY_HOST`（主机名）、`DEPLOY_KEY`（部署私钥）、`DEPLOY_KNOWN_HOSTS`（核实过的主机公钥记录）。推送到 `master` 或在 Actions 页面手动运行。

## 运维

```sh
systemctl list-timers 'ltxlib-*'
journalctl -u ltxlib-checkin.service -u ltxlib-renew.service -n 30 --no-pager
systemctl status ltxlib-console.service ltxlib-proxy.service --no-pager
```

历史记录位于 `/var/lib/ltxlib-checkin/history.sqlite3`，控制台密码哈希与会话版本位于 `/var/lib/ltxlib-console/account.sqlite3`。

## 许可证

[MIT](LICENSE)
