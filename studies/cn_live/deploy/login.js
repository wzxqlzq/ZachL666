"use strict";
const el = (id) => document.getElementById(id);
el("switch").onclick = () => {
  const change = el("change").hidden;
  el("change").hidden = !change;
  el("next").required = el("repeat").required = change;
  el("submit").textContent = change ? "修改并登录" : "登录";
  el("switch").textContent = change ? "返回登录" : "修改密码";
  el("hint").textContent = change
    ? "请输入当前密码和新密码。保存后，其他设备将退出登录。"
    : "输入工作台密码，查看持仓和交易记录。";
  el("error").textContent = "";
};
document.querySelector("form").onsubmit = async (event) => {
  event.preventDefault();
  if (el("submit").disabled) return;
  const data = { password: el("password").value };
  if (!el("change").hidden) {
    if (el("next").value !== el("repeat").value) {
      el("error").textContent = "两次输入的新密码不一致";
      return;
    }
    data.newPassword = el("next").value;
  }
  el("submit").disabled = true;
  el("error").textContent = "";
  try {
    const response = await fetch("/session", {
      method: "POST",
      headers: { "Content-Type": "application/json", "X-Ledger": "local" },
      body: JSON.stringify(data),
    });
    if (response.status === 204) {
      event.target.reset();
      location.replace("/");
      return;
    }
    el("error").textContent =
      {
        401: "密码不正确，请重新输入",
        400: "新密码请使用 14 至 128 个字符，并与原密码不同",
        429: "登录过于频繁，请稍后再试",
      }[response.status] || "登录服务暂不可用，请稍后再试";
  } catch {
    el("error").textContent = "无法连接服务器，请检查网络";
  } finally {
    el("submit").disabled = false;
  }
};
