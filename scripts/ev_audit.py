"""Polymarket EV / 动态手续费 / Maker vs Taker 审计计算器.

用法示例:
    python scripts/ev_audit.py --prob 0.62 --bid 0.52 --ask 0.54 --fee-rate 0.05 --notional 5
"""

from __future__ import annotations

import argparse
import json


def dynamic_taker_fee_rate(price: float, fee_rate: float) -> float:
    """Polymarket 短周期动态吃单费率: fee_rate * p * (1 - p)."""
    p = max(0.0, min(1.0, price))
    return fee_rate * p * (1.0 - p)


def audit_trade(
    prob: float,
    bid: float,
    ask: float,
    fee_rate: float = 0.05,
    notional: float = 5.0,
    min_shares: float = 5.0,
    tp_price: float | None = None,
) -> dict:
    spread = round(ask - bid, 4)

    # Maker 0 费买入 (按 bid 挂单成交)
    maker_shares = notional / bid if bid > 0 else 0.0
    maker_win_payout = tp_price * maker_shares if tp_price is not None else maker_shares
    maker_ev = prob * maker_win_payout - notional
    maker_edge = maker_ev / notional if notional > 0 else 0.0

    # Taker 动态费买入 (买扣份额)
    taker_fee_pct = dynamic_taker_fee_rate(ask, fee_rate)
    taker_fee_usdc = notional * taker_fee_pct
    gross_shares = notional / ask if ask > 0 else 0.0
    net_shares = gross_shares * (1.0 - taker_fee_pct)
    taker_win_payout = tp_price * net_shares if tp_price is not None else net_shares
    taker_ev = prob * taker_win_payout - notional
    taker_edge = taker_ev / notional if notional > 0 else 0.0

    # 保本胜率
    maker_breakeven = (notional / maker_win_payout) if maker_win_payout > 0 else 1.0
    taker_breakeven = (notional / taker_win_payout) if taker_win_payout > 0 else 1.0

    # 1/4 Kelly (按 Maker 与 Taker 中更优者计算)
    def quarter_kelly(p: float, entry: float, eff_fee_pct: float = 0.0) -> float:
        eff_price = entry / (1.0 - eff_fee_pct) if eff_fee_pct < 1.0 else 1.0
        if eff_price <= 0 or eff_price >= 1.0:
            return 0.0
        b = (1.0 - eff_price) / eff_price
        f = (b * p - (1.0 - p)) / b
        return max(0.0, round(f * 0.25, 4))

    if taker_ev > 0 and taker_ev >= maker_ev * 0.85 and spread <= 0.02:
        rec = "BUY_TAKER"
    elif maker_ev > 0:
        rec = "BUY_MAKER"
    else:
        rec = "NO_BET"

    return {
        "recommendation": rec,
        "inputs": {
            "p_fair": prob,
            "bid": bid,
            "ask": ask,
            "spread": spread,
            "fee_rate_param": fee_rate,
            "notional": notional,
            "tp_price": tp_price,
        },
        "maker": {
            "entry": bid,
            "fee_pct": 0.0,
            "shares": round(maker_shares, 4),
            "meets_min_shares": maker_shares >= min_shares,
            "breakeven_prob": round(maker_breakeven, 4),
            "net_edge_pct": round(maker_edge * 100, 2),
            "ev_usdc": round(maker_ev, 4),
            "quarter_kelly": quarter_kelly(prob, bid, 0.0),
        },
        "taker": {
            "entry": ask,
            "fee_pct": round(taker_fee_pct * 100, 3),
            "fee_usdc": round(taker_fee_usdc, 4),
            "net_shares": round(net_shares, 4),
            "meets_min_shares": gross_shares >= min_shares,
            "breakeven_prob": round(taker_breakeven, 4),
            "net_edge_pct": round(taker_edge * 100, 2),
            "ev_usdc": round(taker_ev, 4),
            "quarter_kelly": quarter_kelly(prob, ask, taker_fee_pct),
        },
    }


def main() -> None:
    parser = argparse.ArgumentParser(description="Polymarket 净 EV 与费用审计计算器")
    parser.add_argument("--prob", type=float, required=True, help="主观胜率 (0~1)")
    parser.add_argument("--bid", type=float, required=True, help="盘口买一价")
    parser.add_argument("--ask", type=float, required=True, help="盘口卖一价")
    parser.add_argument("--fee-rate", type=float, default=0.05, help="动态费率乘数 (默认 0.05)")
    parser.add_argument("--notional", type=float, default=5.0, help="下单金额 USDC (默认 5)")
    parser.add_argument("--min-shares", type=float, default=5.0, help="最小份额限制 (默认 5)")
    parser.add_argument("--tp", type=float, default=None, help="可选: 计划提前止盈价格")
    args = parser.parse_args()

    res = audit_trade(
        prob=args.prob,
        bid=args.bid,
        ask=args.ask,
        fee_rate=args.fee_rate,
        notional=args.notional,
        min_shares=args.min_shares,
        tp_price=args.tp,
    )
    print(json.dumps(res, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
