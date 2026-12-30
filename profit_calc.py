#!/usr/bin/env python3
"""Ozon/Lotmi 跨境核价计算器（零依赖，Python 3.9+）。

口径：
- OGL 六档运费：按货值（卢布）+ 实重（克）双维度定档，
  只有 Big / Premium Big 两档计抛，体积重 = 长×宽×高(cm) ÷ 12000，
  与实重取大者计费；其余四档只按实重。
- 22% 增值税按售价 × 22/122 扣除（约占售价 18.03%）。
- 物流平台服务费 2%，单票最低 15₽、最高 200₽。
- 国际运输组织费 0.33%，与平台费、运费分开收取。
- 费率随时可能调整，以卖家后台当期显示为准。

用法示例：
  python3 profit_calc.py --price 475 --cost 72 --weight 1200
  python3 profit_calc.py --price 349 --cost 90 --weight 2600 --size 45x35x25
  python3 profit_calc.py --price 577 --cost 94 --weight 1500 --commission 19
"""

import argparse
import sys

# OGL 六档：(档名, 实重下限g, 实重上限g, 货值下限₽, 货值上限₽,
#            固定费¥, 每克单价¥, 是否计抛)
TIERS = [
    ("Extra Small",   1,    500,      1,   1500,  2.90, 0.0247, False),
    ("Budget",        501,  35000,    1,   1500, 22.25, 0.0164, False),
    ("Small",         1,    2000,     1501, 7000, 15.48, 0.0242, False),
    ("Big",           2001, 35000,    1501, 7000, 34.82, 0.0164, True),
    ("Premium Small", 1,    5000,     7001, 250000, 21.28, 0.0242, False),
    ("Premium Big",   5001, 35000,    7001, 250000, 59.97, 0.0222, True),
]

VOLUMETRIC_DIVISOR = 12000  # 体积重(kg) = 长×宽×高(cm) ÷ 12000


def pick_tier(weight_g, value_rub):
    """按实重 + 货值双维度定档，返回档位元组或 None。"""
    for tier in TIERS:
        _, w_min, w_max, v_min, v_max, *_ = tier
        if w_min <= weight_g <= w_max and v_min <= value_rub <= v_max:
            return tier
    return None


def freight(tier, weight_g, size_cm):
    """返回 (计费重g, 运费¥, 体积重g或None)。"""
    _, _, _, _, _, fixed, per_gram, volumetric = tier
    vol_g = None
    billable_g = weight_g
    if volumetric and size_cm:
        length, width, height = size_cm
        vol_g = length * width * height / VOLUMETRIC_DIVISOR * 1000
        billable_g = max(weight_g, vol_g)
    return billable_g, fixed + per_gram * billable_g, vol_g


def platform_fee(price_cny, rate):
    """物流平台服务费 2%，单票 15–200₽ 封底封顶，折算回人民币。"""
    fee_rub = price_cny * rate * 0.02
    fee_rub = min(max(fee_rub, 15), 200)
    return fee_rub / rate


def calculate(price, cost, weight_g, size_cm, commission_pct, ad_pct, rate):
    """完整核价，返回 dict。price/cost 单位 ¥，weight_g 单位克。"""
    value_rub = price * rate
    tier = pick_tier(weight_g, value_rub)
    if tier is None:
        raise ValueError(
            f"实重 {weight_g}g、货值 {value_rub:,.0f}₽ 不在 OGL 六档覆盖范围内"
            "（实重上限 35kg，货值上限 250000₽），请核对输入。"
        )
    billable_g, ship_fee, vol_g = freight(tier, weight_g, size_cm)

    items = {
        "增值税22%（售价×22/122）": price * 22 / 122,
        f"佣金{commission_pct:g}%": price * commission_pct / 100,
        f"广告预留{ad_pct:g}%": price * ad_pct / 100,
        "其他1%": price * 0.01,
        "物流平台费2%（15–200₽）": platform_fee(price, rate),
        "国际运输组织费0.33%": price * 0.0033,
        "合同费": 1.0,
        "贴单费": 1.5,
        "采购成本": cost,
        "OGL运费": ship_fee,
    }
    net = price - sum(items.values())
    return {
        "tier": tier[0],
        "volumetric": tier[7],
        "value_rub": value_rub,
        "billable_g": billable_g,
        "vol_g": vol_g,
        "ship_fee": ship_fee,
        "items": items,
        "net": net,
        "margin": net / price * 100,
    }


def solve_price(target_margin_pct, cost, weight_g, size_cm,
                commission_pct, ad_pct, rate):
    """反推达到目标利润率所需的最低售价（¥，向上取整到元）。

    运费档位随售价变化，用二分法在 ¥1–20000 区间求解；
    利润率对售价单调递增（跨档跳变除外，取满足条件的最小整数价）。
    """
    lo, hi = 1.0, min(20000.0, 249000 / rate)  # 货值上限 250000₽

    def margin_at(p):
        try:
            return calculate(p, cost, weight_g, size_cm,
                             commission_pct, ad_pct, rate)["margin"]
        except ValueError:
            return -999.0

    if margin_at(hi) < target_margin_pct:
        return None
    for _ in range(60):
        mid = (lo + hi) / 2
        if margin_at(mid) >= target_margin_pct:
            hi = mid
        else:
            lo = mid
    price = int(hi) + 1
    # 跨档可能造成非单调，向上微调确认
    while margin_at(price) < target_margin_pct and price < 20000:
        price += 1
    return price


def parse_size(text):
    if not text:
        return None
    parts = text.lower().replace("×", "x").split("x")
    if len(parts) != 3:
        raise argparse.ArgumentTypeError("尺寸格式应为 长x宽x高，如 45x35x25")
    try:
        return tuple(float(p) for p in parts)
    except ValueError:
        raise argparse.ArgumentTypeError("尺寸必须是数字，如 45x35x25")


def main(argv=None):
    parser = argparse.ArgumentParser(
        description="Ozon/Lotmi 跨境核价计算器：OGL 六档运费 + 增值税 + 佣金全口径净利润")
    parser.add_argument("--price", type=float, required=True, help="售价（¥）")
    parser.add_argument("--cost", type=float, required=True, help="采购成本（¥，含国内运费）")
    parser.add_argument("--weight", type=float, required=True, help="包装后实重（克）")
    parser.add_argument("--size", type=parse_size, default=None,
                        help="包装尺寸 长x宽x高（cm），计抛档需要，如 45x35x25")
    parser.add_argument("--commission", type=float, default=19.0,
                        help="类目佣金率 %%（默认 19，以后台类目为准）")
    parser.add_argument("--ad", type=float, default=2.0,
                        help="广告费预留 %%（默认 2，仅测算预留）")
    parser.add_argument("--rate", type=float, default=12.58,
                        help="汇率 ₽/¥（默认 12.58，按当期调整）")
    args = parser.parse_args(argv)

    try:
        r = calculate(args.price, args.cost, args.weight, args.size,
                      args.commission, args.ad, args.rate)
    except ValueError as exc:
        print(f"错误：{exc}", file=sys.stderr)
        return 1

    print(f"售价 ¥{args.price:,.2f}（货值约 {r['value_rub']:,.0f}₽，汇率 {args.rate}₽/¥）")
    print(f"实重 {args.weight:,.0f}g", end="")
    if args.size:
        print(f"，包装 {args.size[0]:g}×{args.size[1]:g}×{args.size[2]:g}cm", end="")
    print()
    vol_note = "计抛" if r["volumetric"] else "免计抛，只按实重"
    print(f"OGL 档位：{r['tier']}（{vol_note}）")
    if r["vol_g"] is not None:
        print(f"体积重 {r['vol_g']:,.0f}g，计费重取大者 {r['billable_g']:,.0f}g")
    else:
        print(f"计费重 {r['billable_g']:,.0f}g")
    print("-" * 44)
    for name, amount in r["items"].items():
        print(f"  {name:<24} -¥{amount:,.2f}")
    print("-" * 44)
    print(f"净利润 ¥{r['net']:,.2f}，利润率 {r['margin']:.1f}%"
          f"（{'过' if r['margin'] >= 30 else '未过'} 30% 门槛）")

    breakeven = solve_price(0, args.cost, args.weight, args.size,
                            args.commission, args.ad, args.rate)
    target30 = solve_price(30, args.cost, args.weight, args.size,
                           args.commission, args.ad, args.rate)
    if breakeven:
        print(f"保本价约 ¥{breakeven}，30% 利润率所需售价约 ¥{target30}")
    print("注：费率随时可能调整，以卖家后台当期显示为准；重量请用包装后实测。")
    return 0


if __name__ == "__main__":
    sys.exit(main())
