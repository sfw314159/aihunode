# -*- coding: utf-8 -*-
"""v128：刷脸登录 = Windows Hello（系统级生物识别，标准做法）。

为什么不自己写人脸比对：
  · 人脸属于《个人信息保护法》里的敏感个人信息，自研采集/比对要单独同意、
    加密存储、可撤回，成本高且容易踩线；
  · Windows 自带 Hello（红外摄像头刷脸 / 指纹 / PIN），识别与模板都由系统保管，
    程序既不接触人脸图像，也不保存任何生物特征。

本模块只做一件事：向系统要一次「确认是你」的结果。
  available()  系统能不能用、不能用是什么原因
  verify()     弹系统验证框，返回是否通过
"""


def _api():
    from winrt.windows.security.credentials.ui import (  # noqa: WPS433
        UserConsentVerifier, UserConsentVerifierAvailability,
        UserConsentVerificationResult)
    return UserConsentVerifier, UserConsentVerifierAvailability, UserConsentVerificationResult


_AVAIL = {
    "available": "可用（系统会按已注册的方式验证：人脸 / 指纹 / PIN）",
    "device_not_present": "这台机器没有可用的验证设备（缺红外摄像头 / 指纹仪）",
    "not_configured_for_user": "本机还没设置 Windows Hello（去「设置 → 账户 → 登录选项」录入人脸或 PIN）",
    "device_busy": "验证设备忙，稍后再试",
    "disabled_by_policy": "被组策略关闭了",
}

_RESULT = {
    "verified": "通过",
    "device_not_present": "没有可用设备",
    "device_busy": "设备忙",
    "retries_exhausted": "重试次数用完（点错误 / 超时）",
    "canceled": "已取消",
}


_AVAIL_NAMES = ["available", "device_not_present", "not_configured_for_user",
                "disabled_by_policy", "device_busy"]
_RESULT_NAMES = ["verified", "device_not_present", "not_configured_for_user",
                 "disabled_by_policy", "device_busy", "retries_exhausted", "canceled"]


def available():
    """返回 (bool, 说明文字)。"""
    try:
        UCV, _, _ = _api()
        import asyncio
        st = asyncio.run(_await(UCV.check_availability_async()))
        try:
            name = _AVAIL_NAMES[int(st)]
        except Exception:  # noqa: BLE001
            name = str(st).split(".")[-1].lower()
        for k, v in _AVAIL.items():
            if k == name:
                return (name == "available"), v
        return False, "未知状态：%s" % name
    except Exception as e:  # noqa: BLE001
        return False, "系统接口不可用：%s" % e


async def _await(op):
    return await op


def verify(message="请验证身份，登录 AihuNode"):
    """弹 Windows Hello 验证框。返回 (ok, 说明)。会阻塞当前线程，别放 UI 线程。"""
    try:
        UCV, _, _ = _api()
        import asyncio
        res = asyncio.run(_await(UCV.request_verification_async(message)))
        try:
            name = _RESULT_NAMES[int(res)]
        except Exception:  # noqa: BLE001
            name = str(res).split(".")[-1].lower()
        for k, v in _RESULT.items():
            if k == name:
                return (name == "verified"), v
        return False, "未知结果：%s" % name
    except Exception as e:  # noqa: BLE001
        return False, "调用失败：%s" % e
