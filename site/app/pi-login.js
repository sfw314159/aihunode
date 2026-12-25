/* 豆包造物 · Pi 账号最小登录
   原则：只取用户名，不读钱包、不发起支付、不落盘、不写日志 */
(function () {
  var st = document.getElementById('piStatus');
  var who = document.getElementById('piUser');
  var btn = document.getElementById('piBtn');

  function set(txt, cls) {
    if (!st) return;
    st.textContent = txt;
    st.className = 'pi-status' + (cls ? ' ' + cls : '');
  }

  var hasPi = (typeof window.Pi !== 'undefined');

  if (!hasPi) {
    set('当前浏览器没有 Pi SDK：请在 Pi Browser 里打开本页面再登录', 'warn');
    if (btn) { btn.textContent = '请在 Pi Browser 中打开'; btn.disabled = true; }
    return;
  }

  try {
    window.Pi.init({ version: '2.0', sandbox: true });
  } catch (e) {
    set('SDK 初始化失败：' + (e && e.message ? e.message : e), 'warn');
    return;
  }

  set('已检测到 Pi SDK，可以登录', 'ok');

  function onIncompletePaymentFound(p) {
    /* 本手册没有支付功能，只做记录，不发起任何扣款 */
    if (window.console) console.warn('[pi] incomplete payment ignored', p && p.identifier);
  }

  if (!btn) return;

  btn.addEventListener('click', function () {
    btn.disabled = true;
    set('正在请求授权，请在 Pi Browser 弹窗里点 Allow…', 'ok');
    try {
      window.Pi.authenticate(['username'], onIncompletePaymentFound)
        .then(function (auth) {
          var name = (auth && auth.user && auth.user.username) ? auth.user.username : '';
          if (who) who.textContent = name ? ('已登录：' + name) : '已登录，但未取到用户名';
          set('登录成功（仅取用户名）', 'ok');
          if (name) { try { sessionStorage.setItem('doubaozawu_pi_user', name); } catch (e) {} }
        })
        .catch(function (err) {
          var m = err && (err.message || err.error || err);
          set('授权未完成：' + m + '（可再点一次重试）', 'warn');
          btn.disabled = false;
        });
    } catch (e) {
      set('调用失败：' + (e && e.message ? e.message : e), 'warn');
      btn.disabled = false;
    }
  });
})();
