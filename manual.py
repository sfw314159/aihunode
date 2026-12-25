# -*- coding: utf-8 -*-
"""内置文档：技术使用说明书 + 使用声明与许可条款（HTML，供 QTextEdit 渲染）。"""

_CSS = """
<style>
body { color:#e8e2ff; font-size:14px; line-height:160%; }
h1 { color:#ffffff; font-size:22px; }
h2 { color:#b48cff; font-size:17px; margin-top:18px; }
h3 { color:#5ad1ff; font-size:15px; }
p  { color:#d8d0f0; }
li { color:#d8d0f0; }
table { border-collapse:collapse; }
th { background:#241a3f; color:#c9bcf0; font-size:13px; padding:6px; }
td { color:#e0d8f5; font-size:13px; padding:6px; border:1px solid #3a2b62; }
code { color:#37e0a8; font-family:Consolas,monospace; }
.warn { color:#f6c76a; }
.ok   { color:#37e0a8; }
.dim  { color:#9a8fc0; }
</style>
"""

MANUAL_HTML = _CSS + """
<h1>AihuNode · 技术使用说明书</h1>
<p class="dim">AihuNode — Technical Manual　|　V1.66　|　2026-12-07　|　只读检测 · 不接触私钥与助记词</p>
<hr>

<h2>1　产品定位</h2>
<p>本程序是一套<b>只读</b>的 Pi 节点运行状态检测与运维辅助工具，面向在家中或机房自行运行 Pi Node（Docker 容器 / Pi Desktop / Core）的用户。</p>
<ul>
<li>检测范围：容器与进程状态、区块同步高度、出站/入站连接、Peer 数、31400-31409 端口可达性、系统资源、专网延迟。</li>
<li>不修改节点数据、不读写钱包文件、不接触私钥与助记词。</li>
<li>所有结论均由本机实测得出，不依赖第三方平台的数据接口。</li>
</ul>

<h2>2　运行环境</h2>
<table>
<tr><th>项目</th><th>要求</th><th>说明</th></tr>
<tr><td>操作系统</td><td>Windows 10 / 11 64 位</td><td>需管理员权限（写防火墙规则、绑定 443）</td></tr>
<tr><td>运行依赖</td><td>无（单文件 exe）</td><td>绿色版解压即用，不写注册表、不安服务</td></tr>
<tr><td>Docker</td><td>Docker Desktop 已安装并运行</td><td>节点容器名为 testnet2 时自动识别</td></tr>
<tr><td>网络</td><td>可访问公网 443</td><td>受限网络下请配合"Pi 云端通路"</td></tr>
<tr><td>磁盘</td><td>≥ 200 MB 可用</td><td>报告与截图保存在程序目录</td></tr>
</table>

<h2>2.1　换一台机器 / 换一台云服务器（v62）</h2>
<table>
<tr><th>场景</th><th>要做什么</th></tr>
<tr><td>换节点电脑（仍是 Windows + Docker）</td><td>把整个绿色包拷过去直接开。Docker 路径自动探测（Docker Desktop / Rancher Desktop / Podman 都认）；认不出就到「设置 → Docker 路径」填绝对路径；容器名不是 testnet2 就在「节点容器名」填准确名字</td></tr>
<tr><td>Linux / NAS / 另一台电脑上跑节点</td><td>本版本仍只检测<b>本机</b> Docker，不支持跨机读取；远程节点模式在规划中</td></tr>
<tr><td>换一台云服务器（腾讯云 / 阿里云 / AWS / 自建 VPS）</td><td>填 IP + 账号 + 密码，点「☁ 部署云端分流」，程序自动装 haproxy、写入 SNI 分流配置、开 127.0.0.1:9443；看到 ✓ 后再点「一键搞定」</td></tr>
</table>
<p class="dim">部署只新增 /root/pi_sni.cfg 并启动 haproxy，不动系统其它服务；服务器上已有 tun0（10.8.0.1）时自动额外监听 443，没有就只开 9443。</p>

<h2>3　系统架构</h2>
<table>
<tr><th>层</th><th>职责</th><th>关键组件</th></tr>
<tr><td>① 本机检测层</td><td>采集节点、端口、系统指标并打分</td><td>core.dashboard / check_ports / port_states</td></tr>
<tr><td>② 端口层</td><td>把节点十口补齐为可被外部访问的形态</td><td>PortBridge（十口常开）、本机防火墙入站规则</td></tr>
<tr><td>③ 通路层</td><td>只把 Pi 官方域名经自有服务器转发</td><td>CloudLink（本机 443 → 服务器 9443 → SNI 分流）</td></tr>
</table>
<p class="dim">三层相互独立：检测层只读；端口层与本机防火墙相关；通路层只针对 Pi 域名，不接管整机流量。</p>

<h2>4　指标定义</h2>
<table>
<tr><th>指标</th><th>定义</th><th>合格线</th></tr>
<tr><td>健康分</td><td>各分项按权重加权后的总分（满分 100）</td><td>≥ 85 良好，≥ 95 优秀</td></tr>
<tr><td>区块高度</td><td>本地区块高度与网络区块高度对比</td><td>落后 0 个区块</td></tr>
<tr><td>出站 / 入站</td><td>本机主动连出 / 外部连入的节点数（实时）</td><td>出站 ≥ 6，入站 ≥ 5</td></tr>
<tr><td>Peer</td><td>当前可达的对等节点总数</td><td>≥ 12</td></tr>
<tr><td>公网端口</td><td>由外部探测 31400-31409 的实际开放数</td><td>10 / 10</td></tr>
<tr><td>专网延迟</td><td>节点自身共识 qset lag（不是本机 ping）</td><td>≤ 700 ms</td></tr>
</table>
<p class="dim">说明：公网端口采用"外部视角"探测，避免本机自测通、外部实际不通的口径偏差。</p>

<h2>5　首次部署（5 步）</h2>
<ol>
<li>解压绿色版，右键"以管理员身份运行"PiNodeGuardian.exe。</li>
<li>阅读并同意使用声明（仅首次）。</li>
<li>点首页"专网设置"，填服务器 IP、SSH 账号、密码（填一次即记忆）。</li>
<li>点"⚡ 一键搞定"：自动放行防火墙、放行云端域名、开启 Pi 云端通路。</li>
<li>重启 Pi Desktop，进入 Pi App 页面，应能看到生态内容与社区贴。</li>
</ol>

<h2>6　日常使用（4 步）</h2>
<ol>
<li>开机后启动程序，等待 10 秒让首轮检测完成（首次会显示"检测中"）。</li>
<li>顶部中间的<b>总开关</b>决定一切：绿色"已开启"=检测/保活/专网转发全部工作；红色"已停用"=全部停止。点关闭会弹二次确认，确认后断开专网转发链路；停用期间下方所有分项按钮置灰锁定，不能再单独操作。</li>
<li>首页默认只展开<b>节点健康</b>与<b>节点专网</b>两块，其余 8 块为折叠条：点「▾ 内容」展开、点「▸ 内容」收起、点「详情」看完整指标。</li>
<li>看顶部三胶囊（同步 / 公网端口 / Peer）与健康分数；低于 85 时点"查看完整结果"，按"注意"条目逐项处理。</li>
</ol>

<h2>6.1　专网状态怎么判（v61）</h2>
<ul>
<li><b>后台每 30 秒实测一次服务器 SSH</b>，与"是否点过保存并登录"无关，程序重启后同样能判。</li>
<li>绿「✔ 云端通路已连接｜通」：通道已建立，且共识延迟 ≤ 700 ms。</li>
<li>黄「✔ 云端通路已连接｜延迟偏高」：通道已建立，但延迟 &gt; 700 ms（链通、质量差）。</li>
<li>红「✘ 通道未建立｜不通」：SSH 与 VPN 都不通。</li>
<li>延迟数字取自节点自身共识 qset lag，<b>不是本机 ping 专网服务器</b>；"节点已运行 X 小时"是 Core 运行时长，与通道无关。</li>
</ul>

<h2>7　故障排查</h2>
<table>
<tr><th>现象</th><th>根因</th><th>处置</th></tr>
<tr><td>Pi App 页面白屏 / 一直转圈</td><td>Pi 官方域名被 DNS 污染或在 TLS 阶段被重置</td><td>开启"Pi 云端通路"；或换用可用出口</td></tr>
<tr><td>公网端口显示 3/10</td><td>路由未映射、Docker 只发布了 3 个端口</td><td>点"十口常开"补齐；路由器做端口映射</td></tr>
<tr><td>入站长期为 0</td><td>上游 NAT 或运营商封禁入站</td><td>改用中转/跳板出口，或确认公网 IP</td></tr>
<tr><td>区块落后持续增大</td><td>Core 未同步、磁盘或内存不足</td><td>重启 Core；检查"系统资源"占用</td></tr>
<tr><td>专网延迟 &gt; 700 ms</td><td>出口线路质量差或跨境链路拥塞</td><td>更换出口节点；避开高峰</td></tr>
<tr><td>app-studio.minepi.com 503</td><td>官方该子域服务异常（证书亦已过期）</td><td>属官方故障，非本机问题，等待恢复</td></tr>
</table>

<h2>8　安全与合规</h2>
<ul>
<li><b>只读原则</b>：检测过程不写入节点数据，不改配置，不触碰私钥/助记词。</li>
<li><b>最小化放行</b>：通路层只放行 Pi 官方域名，不做通用代理、不接管整机流量。</li>
<li><b>禁用用途</b>：不得用于任何违法用途、跨境接入代理、算力出租或攻击他人网络。</li>
<li><b>凭据存储</b>：服务器账号密码保存在程序目录 settings.json，建议配合本机账户权限管理。</li>
</ul>

<h2>9　配置与数据</h2>
<table>
<tr><th>文件</th><th>位置</th><th>内容</th></tr>
<tr><td>settings.json</td><td>exe 同目录</td><td>服务器地址/账号、界面语言、声明同意状态</td></tr>
<tr><td>报告截图</td><td>程序目录</td><td>体检报告导出图，可自行删除</td></tr>
<tr><td>hosts 片段</td><td>系统 hosts（带标记块）</td><td>仅在"云端通路"开启期间存在，关闭即还原</td></tr>
</table>

<h2>10　版本记录</h2>
<table>
<tr><th>版本</th><th>变更</th></tr>
<tr><td>v65</td><td>总开关语义统一：关闭 = 真的断（停检测 + 停十口转发 + 断云端通路），8 栏状态字同步变灰「⏸ 已暂停」，不再挂着最后一帧的绿「通」；顶部横幅写明「十口转发与云端通路已断开，节点端口对外不可达」；重新开启后自动恢复检测</td></tr>
    <tr><td>v64</td><td>视觉改版：新图标（金 π + 三相生环，7 档 ico）、启动页换主视觉（玄紫底·金 π·青碧标题），主界面标题改青碧绿；配色按五行相生走 水生木→木生火→火生土→土生金→金生水</td></tr>
    <tr><td>v63</td><td>首页每栏加“常显状态”：折叠成一条时，标题右侧直接显示运行状态（已同步/落后几块、十口通几口、实时速率、服务几个在跑、CPU·内存、版本识别几项、隧道通没通、说明书标记），开没开、好没好一眼可见，不用再展开</td></tr>
    <tr><td>v62</td><td>通用化：Docker 路径自动探测（支持 Rancher/Podman，可手动指定）；节点容器名可配置、按镜像名识别；服务器弹窗新增「☁ 部署云端分流」，换新云服务器一键装 haproxy 并开 9443</td></tr>
<tr><td>v61</td><td>专网状态判定重做：后台每 30 秒实测 SSH 通道，状态与"已连接/延迟"分开表达；延迟高只标"延迟偏高"，不再误报"不通"；详情页措辞与状态一致</td></tr>
<tr><td>v60</td><td>顶部总控开关（二次确认 + 分项锁定）；卡片默认折叠、只留健康与专网；关于面板加开发者信息与一键复制微信；状态绿通红不通黄待确认统一</td></tr>
<tr><td>v59</td><td>三处连接状态统一为"通/不通"大标签；中英双语</td></tr>
<tr><td>v58</td><td>启动页美化；首页新增"使用说明与条款"板块；界面配色与卡片统一</td></tr>
<tr><td>v57</td><td>服务器设置改为"一键搞定"简单模式；节点专网卡片精简；中英切换</td></tr>
<tr><td>v56</td><td>新增 Pi 云端通路（白名单隧道），不依赖 OpenVPN</td></tr>
<tr><td>v55</td><td>十口常开（PortBridge），本机口径与外部口径统一</td></tr>
</table>
<h2>11　技术交流</h2>
<p>开发者：<b>王晟阳</b></p>
<p class="dim">仅限技术交流：安装、检测口径、端口与通路等方式类问题；不提供投资建议、代跑节点、算力相关服务。加好友请注明来意。</p>
<p class="dim">本工具为第三方运维辅助程序，与 Pi Network 官方无任何关联；不做交易、不承诺收益。</p>

<p class="dim">— 文档结束 —</p>
"""

TERMS_HTML = _CSS + """
<h1>使用声明与许可条款</h1>
<p class="dim">Terms of Use &amp; License　|　版本 20261128</p>
<hr>

<h2>一　许可</h2>
<p>本软件以"绿色免安装"形式提供，授予你在自有设备上免费使用、复制用于个人运维的权利。你可以把完整压缩包原样分享给他人，但不得单独分发二进制文件而不附带本声明。</p>

<h2>二　用途限制（重要）</h2>
<ol>
<li>本软件为<b>只读检测与运维辅助工具</b>，不得用于任何违反法律法规、部门规章或所在地法律的用途。</li>
<li>不得用于访问、穿透或连接境外网站与服务，不得用于任何形式的跨境网络接入、代理中转、翻墙等用途。</li>
<li>不得用于算力调用、算力出租、算力交易、挖矿、算力农场等任何算力相关经营或获利活动。</li>
<li>不得用于攻击、扫描、侵入他人网络或系统，不得干扰他人网络正常通信。</li>
<li>不得用于规避监管、逃避审计、伪造数据，或任何危害网络安全、国家安全的活动。</li>
</ol>

<h2>三　责任与风险</h2>
<ol>
<li>本软件按"现状"提供，不作任何明示或默示担保，使用风险由使用者自行承担。</li>
<li>使用者应自行确认其所在国家/地区对 Pi 节点运行、端口转发、加密货币相关活动的要求；因使用本软件产生的合规责任与后果由使用者承担。</li>
<li>因误用本软件（包括但不限于上述禁止用途）造成的任何损失，开发者不承担责任。</li>
</ol>

<h2>四　隐私</h2>
<p>本软件不在后台回传任何运行数据；检测结果只保存在本机。<span class="warn">服务器账号与密码保存在程序目录 settings.json，请勿把该文件随软件一起公开分享。</span></p>

<h2>五　同意</h2>
<p>勾选"我同意并继续"即表示你已阅读、理解并接受上述全部条款。</p>
<h2>六　技术交流</h2>
<p>开发者：<b>王晟阳</b></p>
<p class="dim">仅限技术交流，不提供投资建议、代跑节点、算力相关服务。</p>

<p class="dim">— 条款结束 —</p>
"""


def _en():
    try:
        import i18n
        return i18n.is_en()
    except Exception:  # noqa: BLE001
        return False


def manual_html():
    if _en():
        try:
            import manual_en
            return manual_en.MANUAL_HTML_EN
        except Exception:  # noqa: BLE001
            pass
    return MANUAL_HTML


def terms_html():
    if _en():
        try:
            import manual_en
            return manual_en.TERMS_HTML_EN
        except Exception:  # noqa: BLE001
            pass
    return TERMS_HTML
