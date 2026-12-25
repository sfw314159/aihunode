# -*- coding: utf-8 -*-
"""English version of the built-in manual & terms (v91).

Mirrors manual.py section by section, so the whole document flips
to English when the UI language is English.
"""

from manual import _CSS

MANUAL_HTML_EN = _CSS + """
<h1>AihuNode · Technical Manual</h1>
<p class="dim">AihuNode　|　V1.66　|　read-only checks · never touches private keys or seed phrases</p>
<hr>

<h2>1　What this tool is</h2>
<p>A <b>read-only</b> health-check and ops helper for a Pi node you run yourself (Docker container / Pi Desktop / Core).</p>
<ul>
<li>Covers: container &amp; process state, ledger height, outbound/inbound peers, peer count, reachability of ports 31400-31409, system resources, tunnel latency.</li>
<li>Never changes node data, never reads or writes wallet files, never touches private keys or seed phrases.</li>
<li>Every result is measured on this machine; no third-party data API is involved.</li>
</ul>

<h2>2　Requirements</h2>
<table>
<tr><th>Item</th><th>Requirement</th><th>Notes</th></tr>
<tr><td>OS</td><td>Windows 10 / 11 64-bit</td><td>Admin rights needed (firewall rules, binding 443)</td></tr>
<tr><td>Dependencies</td><td>None (single exe)</td><td>Portable: unzip and run, no registry, no service</td></tr>
<tr><td>Docker</td><td>Docker Desktop installed and running</td><td>Auto-detects a container named testnet2</td></tr>
<tr><td>Network</td><td>Outbound 443 available</td><td>On restricted networks use the Pi cloud path</td></tr>
<tr><td>Disk</td><td>≥ 200 MB free</td><td>Reports and screenshots are saved next to the exe</td></tr>
</table>

<h2>2.1　Moving to another machine or cloud server</h2>
<table>
<tr><th>Case</th><th>What to do</th></tr>
<tr><td>Another Windows + Docker PC</td><td>Copy the whole folder and start it. The Docker path is auto-detected (Docker Desktop / Rancher / Podman). If not found, fill the absolute path in Settings → Docker path. If the container has another name, type it in "container name".</td></tr>
<tr><td>Linux / NAS / remote host</td><td>This build only inspects the <b>local</b> Docker; cross-host reading is not supported yet.</td></tr>
<tr><td>New cloud server (Tencent / Aliyun / AWS / VPS)</td><td>Enter IP + user + password, press "Deploy cloud route": haproxy is installed, SNI routing is written, 127.0.0.1:9443 is opened. Then press "One-click connect".</td></tr>
</table>
<p class="dim">Deployment only adds /root/pi_sni.cfg and starts haproxy; other services are untouched. If tun0 (10.8.0.1) already exists, 443 is also listened on; otherwise only 9443.</p>

<h2>3　Architecture</h2>
<table>
<tr><th>Layer</th><th>Job</th><th>Components</th></tr>
<tr><td>① Local check</td><td>Collect node, port and system metrics, then score them</td><td>core.dashboard / check_ports / port_states</td></tr>
<tr><td>② Port layer</td><td>Make the ten ports reachable from outside</td><td>PortBridge (10 ports open), inbound firewall rules</td></tr>
<tr><td>③ Route layer</td><td>Forward only Pi official domains through your own server</td><td>CloudLink (local 443 → server 9443 → SNI split)</td></tr>
</table>
<p class="dim">The three layers are independent: checks are read-only, the port layer only touches the local firewall, the route layer only carries Pi domains.</p>

<h2>4　Metric definitions</h2>
<table>
<tr><th>Metric</th><th>Definition</th><th>Pass line</th></tr>
<tr><td>Health score</td><td>Weighted sum of all sub-scores (max 100)</td><td>≥ 85 good, ≥ 95 excellent</td></tr>
<tr><td>Ledger height</td><td>Local height vs network height</td><td>0 blocks behind</td></tr>
<tr><td>Out / In</td><td>Peers you dial out / peers dialing in (live)</td><td>Out ≥ 6, In ≥ 5</td></tr>
<tr><td>Peers</td><td>Currently reachable peers</td><td>≥ 12</td></tr>
<tr><td>Public ports</td><td>Ports 31400-31409 really open as seen from outside</td><td>10 / 10</td></tr>
<tr><td>Tunnel latency</td><td>The node's own consensus qset lag (not a ping)</td><td>≤ 700 ms</td></tr>
</table>
<p class="dim">Ports are probed from an external viewpoint, so "works locally but not outside" cannot be mistaken for OK.</p>

<h2>5　First-time setup (5 steps)</h2>
<ol>
<li>Unzip and run PiNodeGuardian.exe as administrator.</li>
<li>Read and accept the Terms of Use (first run only).</li>
<li>Open "Tunnel settings", enter server IP, SSH user and password (remembered after one entry).</li>
<li>Press "⚡ One-click connect": firewall rule, cloud domain routing and the Pi cloud path are set up.</li>
<li>Restart Pi Desktop and open the Pi App page; ecosystem content should appear.</li>
</ol>

<h2>6　Daily use (4 steps)</h2>
<ol>
<li>Start the app and wait ~10 s for the first check ("Checking…").</li>
<li>The two top switches are independent: <b>Tunnel</b> controls the private-network channel and port forwarding, <b>Monitor</b> controls checks, probing and keep-alive. Turning one off never touches the other.</li>
<li>By default only <b>Node Health</b> and <b>Private Network</b> are expanded; the other blocks stay folded — click "▸ Body" / "▾ Body" to toggle, "Details" for full metrics.</li>
<li>Watch the three chips (Sync / public ports / Peers) and the health score; below 85 open "Full report" and work through the warnings.</li>
</ol>

<h2>6.1　How tunnel state is judged</h2>
<ul>
<li>SSH is measured every 30 s in the background, independent of any button you clicked before.</li>
<li>Green "connected": channel established and consensus lag ≤ 700 ms.</li>
<li>Yellow "connected · high latency": channel up but lag &gt; 700 ms.</li>
<li>Red "not connected": neither SSH nor VPN works.</li>
<li>Latency comes from the node's consensus qset lag, <b>not</b> from pinging the server. "Core uptime" is just how long Core has been running.</li>
</ul>

<h2>7　Troubleshooting</h2>
<table>
<tr><th>Symptom</th><th>Cause</th><th>Fix</th></tr>
<tr><td>Pi App page blank / spinning</td><td>Pi domains poisoned by DNS or reset during TLS</td><td>Enable the Pi cloud path or switch egress</td></tr>
<tr><td>Public ports 3/10</td><td>Router has no mapping, Docker published only 3 ports</td><td>Use "10 ports open"; map ports on the router</td></tr>
<tr><td>Inbound stays 0</td><td>Upstream NAT or ISP blocks inbound</td><td>Use a relay/jump host or confirm the public IP</td></tr>
<tr><td>Lag keeps growing</td><td>Core stalled, low disk or RAM</td><td>Restart Core; check System resources</td></tr>
<tr><td>Tunnel latency &gt; 700 ms</td><td>Poor egress line or congested cross-border link</td><td>Change egress node; avoid peak hours</td></tr>
<tr><td>app-studio.minepi.com 503</td><td>Official sub-domain outage (certificate expired too)</td><td>Official-side issue; wait for recovery</td></tr>
</table>

<h2>8　Safety &amp; compliance</h2>
<ul>
<li><b>Read-only</b>: no writes to node data, no config changes, no access to keys or seed phrases.</li>
<li><b>Minimal exposure</b>: the route layer only carries Pi official domains — no general proxy, no whole-machine traffic.</li>
<li><b>Forbidden uses</b>: anything illegal, cross-border proxy, compute renting or attacking other networks.</li>
<li><b>Credentials</b>: the server password lives in settings.json next to the exe; protect it with file permissions.</li>
</ul>

<h2>9　Config &amp; data</h2>
<table>
<tr><th>File</th><th>Location</th><th>Content</th></tr>
<tr><td>settings.json</td><td>Next to the exe</td><td>Server address/login, UI language, terms acceptance</td></tr>
<tr><td>Report images</td><td>Program folder</td><td>Exported health reports, safe to delete</td></tr>
<tr><td>hosts block</td><td>System hosts (marked block)</td><td>Exists only while the cloud path is on; restored when off</td></tr>
</table>

<h2>10　Changelog</h2>
<table>
<tr><th>Version</th><th>Change</th></tr>
<tr><td>v91</td><td>Full English UI + English manual/terms; live language switch without restart</td></tr>
<tr><td>v89</td><td>Language applied at the moment text is written, so background refresh no longer flashes Chinese</td></tr>
<tr><td>v88</td><td>Bilingual coverage of cards, switches, buttons and the folded header art</td></tr>
<tr><td>v87</td><td>Close button asks Yes/No and exits the whole panel (cloud deploy and cloud provider included)</td></tr>
<tr><td>v85</td><td>Cloud provider &amp; expiry card; Tunnel and Monitor split into two switches; equal-height cards</td></tr>
<tr><td>v84</td><td>Visual refresh: soft shadows, gradients, glow, rewritten localization panel</td></tr>
</table>

<h2>11　Contact</h2>
<p>Developer: <b>Wang Shengyang</b></p>
<p class="dim">Technical exchange only (install, metric definitions, ports and routing). No investment advice, no hosting, no compute services.</p>
<p class="dim">Third-party ops helper, not affiliated with Pi Network; no trading, no earnings promise.</p>

<p class="dim">— End of document —</p>
"""

TERMS_HTML_EN = _CSS + """
<h1>Terms of Use &amp; License</h1>
<p class="dim">Version 20261128</p>
<hr>

<h2>1　License</h2>
<p>Provided as a portable package. You may use and copy it free of charge for your own operations. You may share the complete package as-is, but you must not distribute the binary alone without this notice.</p>

<h2>2　Restrictions (important)</h2>
<ol>
<li>This is a <b>read-only check and ops helper</b>. It must not be used for anything against the law or regulations of your jurisdiction.</li>
<li>It must not be used to access, tunnel or connect to restricted websites and services, nor for any cross-border proxying.</li>
<li>It must not be used for compute resale, mining, compute farms or any compute-related business.</li>
<li>It must not be used to attack, scan or intrude into other networks or systems, or to disrupt their traffic.</li>
<li>It must not be used to evade supervision or audits, forge data, or endanger network or national security.</li>
</ol>

<h2>3　Liability and risk</h2>
<ol>
<li>Provided "as is", with no warranty of any kind. You use it at your own risk.</li>
<li>You are responsible for checking the rules of your country/region on Pi nodes, port forwarding and crypto-related activity.</li>
<li>The developer is not liable for damage caused by misuse, including the forbidden uses above.</li>
</ol>

<h2>4　Privacy</h2>
<p>No runtime data is sent anywhere; results stay on this machine. <span class="warn">The server account and password are stored in settings.json next to the exe — do not publish that file together with the app.</span></p>

<h2>5　Acceptance</h2>
<p>Checking "I have read and agree" means you have read, understood and accepted all of the above.</p>
<h2>6　Contact</h2>
<p>Developer: <b>Wang Shengyang</b></p>
<p class="dim">Technical exchange only; no investment advice, no hosting, no compute services.</p>

<p class="dim">— End of terms —</p>
"""
