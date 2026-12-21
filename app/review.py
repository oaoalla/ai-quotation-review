from __future__ import annotations

from decimal import Decimal, ROUND_HALF_UP

from .schemas import QuoteData


CENT = Decimal("0.01")


def money(value: Decimal) -> str:
    return str(value.quantize(CENT, rounding=ROUND_HALF_UP))


def display_money(value: Decimal) -> str:
    return f"{'-' if value < 0 else ''}¥{money(abs(value))}"


def review(data: QuoteData) -> dict:
    missing: list[str] = []
    blockers: list[str] = []
    warnings: list[str] = []
    anomalies: list[str] = []
    item_amounts: list[str | None] = []

    if not data.customer_name or not data.customer_name.strip():
        missing.append("客户名称")
        blockers.append("客户名称缺失")
    if not data.delivery_requirement or not data.delivery_requirement.strip():
        missing.append("交货要求")
        warnings.append("交货要求缺失")
    if not data.items:
        blockers.append("至少需要一条产品明细")

    total = Decimal("0")
    complete = bool(data.items)
    for index, item in enumerate(data.items, start=1):
        prefix = f"第{index}项"
        for field, label, critical in (
            (item.product_name, "产品名称", True),
            (item.specification, "规格", False),
            (item.material, "材质", False),
            (item.quantity, "数量", True),
            (item.unit, "单位", True),
            (item.unit_price, "单价", True),
            (item.surface_treatment, "表面处理", False),
        ):
            if field is None or (isinstance(field, str) and not field.strip()):
                missing.append(f"{prefix}{label}")
                message = f"{prefix}{label}缺失"
                if label == "单价":
                    message += "，需要人工确认"
                (blockers if critical else warnings).append(message)

        if item.quantity is not None and item.quantity <= 0:
            blockers.append(f"{prefix}数量必须大于零")
        if item.unit_price is not None and item.unit_price < 0:
            blockers.append(f"{prefix}单价不能为负数")
        if item.customer_total_price is not None and item.customer_total_price < 0:
            blockers.append(f"{prefix}客户填写金额不能为负数")

        if item.quantity is None or item.unit_price is None or item.quantity <= 0 or item.unit_price < 0:
            item_amounts.append(None)
            complete = False
            continue

        calculated = (item.quantity * item.unit_price).quantize(CENT, rounding=ROUND_HALF_UP)
        item_amounts.append(money(calculated))
        total += calculated
        if item.customer_total_price is not None and calculated != item.customer_total_price:
            anomalies.append(
                f"{prefix}金额不一致：客户填写{display_money(item.customer_total_price)}，程序计算{display_money(calculated)}，差额{display_money(item.customer_total_price - calculated)}"
            )

    if data.customer_total_price is None:
        missing.append("客户填写总金额")
        warnings.append("客户填写总金额缺失")
    elif data.customer_total_price < 0:
        blockers.append("客户填写总金额不能为负数")

    calculated_total = money(total) if complete else None
    difference = None
    if complete and data.customer_total_price is not None and data.customer_total_price >= 0:
        difference = money(data.customer_total_price - total)
        if total != data.customer_total_price:
            anomalies.append(
                f"整单金额不一致：客户填写{display_money(data.customer_total_price)}，程序计算{display_money(total)}，差额{display_money(data.customer_total_price - total)}。金额校验异常。"
            )
    blockers.extend(anomalies)
    return {
        "item_amounts": item_amounts,
        "calculated_total": calculated_total,
        "customer_total_price": money(data.customer_total_price) if data.customer_total_price is not None else None,
        "difference": difference,
        "missing_fields": missing,
        "anomalies": anomalies,
        "blockers": blockers,
        "warnings": warnings,
        "can_confirm": not blockers,
    }
