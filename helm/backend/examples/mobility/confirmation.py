"""出行取消示例的确认策略。只读原话和上一轮已核实报价，实际接口由工作流显式绑定。"""
import re


def offered_quote(inputs):
    """只把查价子流程的真实报价出口作为下一轮可确认凭据，其他出口会清空旧报价。"""
    selected = inputs["selected"]
    receipt = inputs["message"].get("sceneResult", {})
    plan = inputs["message"]["routePlan"]
    if selected.get("kind") != "intent" or plan.get("route") != "cancellation_fee_preview":
        return {}
    if selected.get("condition", {}).get("intent") != plan["route"]:
        return {}
    source = receipt.get("origin", {})
    binding = selected.get("workflow", {})
    if any(not source.get(k) or source[k] != binding.get(k) for k in ("workflowId", "revision")):
        return {}
    if receipt.get("terminals") != ["quoted"] or len(receipt.get("outputs", [])) != 1:
        return {}
    quote = receipt["outputs"][0]
    if not isinstance(quote, dict) or plan.get("refs") != [quote.get("orderId")]:
        return {}
    if not isinstance(quote.get("orderId"), str) or not re.fullmatch(r"[A-Z][0-9]{4,}", quote["orderId"]):
        return {}
    if not isinstance(quote.get("quoteId"), str) or not quote["quoteId"].strip():
        return {}
    if type(quote.get("amountFen")) is not int or quote["amountFen"] < 0:
        return {}
    amount = quote["amountFen"]
    return dict(orderId=quote["orderId"], amountFen=amount, quoteId=quote["quoteId"],
                amountYuan=f"{amount // 100}.{amount % 100:02d}")


def confirm_quote(inputs):
    """只接受单独一条确认指令。多单、否定、更正、反问、金额或订单不明均回到核对。"""
    raw = inputs["original"].strip()
    previous = inputs["session"].get("cancellationQuote") or {}
    denied = {"confirmed": False, "orderId": "", "quoteId": "", "amountFen": 0}
    # 整句匹配保证改写、历史消息或同句中被否定的确认均无法转成指令。
    action = re.fullmatch(
        r"(?:我)?确认取消(?:订单)?\s*([A-Za-z][0-9]{4,})(?=[\s,，同接费报取])\s*[,，]?\s*"
        r"(?:(?:接受|同意)?(?:取消)?(?:费|费用|报价)?(?:为|是)?\s*)"
        r"([0-9]{1,9})(?:\.([0-9]{1,2}))?\s*元[。！!]?", raw)
    if not action or not isinstance(previous, dict):
        return denied
    order = action[1].upper()
    amount = int(action[2]) * 100 + int((action[3] or "").ljust(2, "0"))
    if order != previous.get("orderId") or type(previous.get("amountFen")) is not int or amount != previous["amountFen"]:
        return denied
    if not isinstance(previous.get("quoteId"), str) or not previous["quoteId"].strip():
        return denied
    return {"confirmed": True, "orderId": order, "amountFen": amount, "quoteId": previous["quoteId"]}
