import sys
import time
import random
from decimal import Decimal, ROUND_DOWN, getcontext
from pathlib import Path
from datetime import datetime, timedelta, timezone
import logging

# 設置日誌
logging.basicConfig(level=logging.INFO, format='%(asctime)s [%(levelname)s] %(message)s')
logger = logging.getLogger(__name__)

# 保證可直接運行找到 aster_futures_dao / bp_dao
ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import yaml

from bp_dao.http import BackpackClient
from bp_dao.markets import MarketsDAO
from bp_dao.order import OrderDAO
from aster_futures_dao.http import AsterFuturesClient
from aster_futures_dao.trade import TradeDAO
from aster_futures_dao.market import MarketDataDAO

getcontext().prec = 28

def load_config(path: str) -> dict:
    p = Path(path)
    if not p.exists():
        raise FileNotFoundError(f"配置文件不存在: {p}")
    with p.open("r", encoding="utf-8") as f:
        return yaml.safe_load(f)

def decimals_from_tick(tick_str: str) -> int:
    try:
        return max(0, -Decimal(str(tick_str)).as_tuple().exponent)
    except Exception:
        return 6

def floor_to_increment(value: Decimal, increment: Decimal) -> Decimal:
    if increment <= 0:
        return value
    n = (value // increment) * increment
    return n.quantize(increment, rounding=ROUND_DOWN)

def pick_quantity(trade_cfg: dict, min_decimals: int = 2) -> str:
    """從 trade 設定中選擇下單數量：支援 min/max/increment 與舊 quantity"""
    base_q = Decimal(str(trade_cfg.get("quantity", "0.15")))
    qmin = Decimal(str(trade_cfg.get("quantity_min", base_q)))
    qmax = Decimal(str(trade_cfg.get("quantity_max", base_q)))
    if qmax < qmin:
        qmin, qmax = qmax, qmin
    if qmax == qmin:
        q = qmin
    else:
        r = Decimal(str(random.random()))
        q = qmin + (qmax - qmin) * r
    inc = Decimal(str(trade_cfg.get("quantity_increment", "0.01")))
    steps = (q / inc).to_integral_value(rounding=ROUND_DOWN)
    q = steps * inc
    return format(q, f".{min_decimals}f").rstrip('0').rstrip('.')

def pick_seconds(trade_cfg: dict, base_key: str, min_key: str, max_key: str, jitter_key: str = None) -> int:
    """從 trade 讀取秒數，支援 base / min-max / jitter（秒）"""
    base = int(trade_cfg.get(base_key, 0))
    vmin = trade_cfg.get(min_key)
    vmax = trade_cfg.get(max_key)
    if vmin is not None and vmax is not None:
        lo = int(vmin)
        hi = int(vmax)
        if hi < lo:
            lo, hi = hi, lo
        val = random.randint(lo, hi)
    else:
        val = base
    if jitter_key:
        jit = int(trade_cfg.get(jitter_key, 0))
        if jit > 0:
            val += random.randint(-jit, jit)
            if val < 0:
                val = 0
    return int(val)

def resolve_symbol(markets: MarketsDAO, requested_symbol: str, base_hint: str, want_perp: bool = True) -> str:
    all_mkts = markets.markets()
    candidates = []
    if isinstance(all_mkts, list):
        for m in all_mkts:
            try:
                sym = m.get("symbol") or m.get("s")
                if not sym:
                    continue
                if base_hint and base_hint.upper() not in sym.upper():
                    continue
                candidates.append(sym)
            except Exception:
                continue
    if want_perp:
        perp = [s for s in candidates if "PERP" in s.upper()]
        if perp:
            return perp[0]
    if candidates:
        return candidates[0]
    return requested_symbol

def get_bp_price_increment_and_decimals(markets: MarketsDAO, symbol: str, debug: bool = False) -> tuple[Decimal, int]:
    mk = markets.market(symbol)
    price_increment_s = None
    if isinstance(mk, dict):
        price_increment_s = mk.get("priceIncrement") or mk.get("tickSize") or mk.get("priceTickSize")
        if not price_increment_s:
            pd = mk.get("priceDecimal") or mk.get("pricePrecision")
            if pd is not None:
                price_increment_s = str(Decimal(1) / (Decimal(10) ** int(pd)))
    if not price_increment_s:
        price_increment_s = "0.1"  # ETH價格步進通常為0.1
    price_increment = Decimal(str(price_increment_s))
    price_decimals = decimals_from_tick(str(price_increment))
    if debug:
        logger.info(f"[BP] market price_increment={price_increment} (decimals={price_decimals}) raw_market_keys={list(mk.keys()) if isinstance(mk, dict) else 'N/A'}")
    return price_increment, price_decimals

def get_bp_last_price(markets: MarketsDAO, symbol: str) -> Decimal:
    ticker = markets.ticker(symbol)
    last_price_s = None
    if isinstance(ticker, dict):
        last_price_s = ticker.get("c") or ticker.get("lastPrice") or ticker.get("price")
    if last_price_s is None:
        raise RuntimeError("无法获取最新价格")
    return Decimal(str(last_price_s))

def place_bp_limit_order(orders: OrderDAO, symbol: str, side: str, price_str: str, quantity: str) -> dict:
    return orders.execute(
        symbol=symbol,
        side=side,
        orderType="Limit",
        price=price_str,
        quantity=str(quantity),
    )

def extract_bp_order_id(resp: dict) -> str:
    if isinstance(resp, list) and resp:
        item = resp[0]
        return str(item.get("orderId") or item.get("id") or item.get("orderID") or "")
    if isinstance(resp, dict):
        return str(resp.get("orderId") or resp.get("id") or resp.get("orderID") or "")
    return ""

def check_bp_order_status_alternative(orders: OrderDAO, order_id: str, symbol: str) -> tuple[bool, str]:
    try:
        info = orders.get(orderId=order_id, symbol=symbol)
        if isinstance(info, dict):
            status = str(info.get("status") or "").upper()
            if status == "FILLED":
                return True, "FILLED"
            filled = Decimal(str(info.get("filledQuantity") or info.get("executedQty") or "0"))
            qty = Decimal(str(info.get("quantity") or info.get("origQty") or "0"))
            if qty > 0 and filled >= qty:
                return True, f"FILLED (filled: {filled}, total: {qty})"
            return False, f"{status or 'PENDING'} (filled: {filled}, total: {qty})"
        return False, "UNKNOWN"
    except Exception as e:
        msg = str(e)
        if "404" in msg or "NOT_FOUND" in msg or "Order not found" in msg:
            logger.debug(f"订单 {order_id} 查询返回 NotFound，可能已成交或清理。")
            return None, "NOT_FOUND_MAYBE_FILLED"
        return False, f"ERROR: {msg}"

def cancel_bp_order(orders: OrderDAO, order_id: str, symbol: str) -> dict:
    return orders.cancel(orderId=order_id, symbol=symbol)

def hedge_on_aster_futures(trade: TradeDAO, symbol: str, side: str, quantity: str, recv_window: int) -> dict:
    order_resp = trade.place_order(
        symbol=symbol,
        side=side,
        order_type="MARKET",
        quantity=Decimal(quantity),
        recv_window=recv_window,
    )
    logger.info(f"[Aster合约] 下单成功: {order_resp}")
    return order_resp

def safe_aster_market(trade: TradeDAO, symbol: str, side: str, quantity: str, recv_window: int,
                      max_retries: int = 4, base_delay: float = 0.7):
    for i in range(max_retries):
        try:
            resp = hedge_on_aster_futures(trade, symbol, side, quantity, recv_window)
            return True, resp
        except Exception as e:
            msg = str(e)
            transient = any(x in msg for x in [
                "HTTP 5", "timeout", "temporarily", "temporarily unavailable",
                "Connection", "Remote end closed", "ProtocolError"
            ])
            if not transient:
                return False, msg
            delay = base_delay * (2 ** i) + random.random() * 0.3
            logger.warning(f"[Aster] 5xx/網路錯誤，第 {i+1}/{max_retries} 次重試前等待 {delay:.2f}s… | {msg}")
            time.sleep(delay)
    return False, f"Aster 連續 {max_retries} 次失敗（伺服器/網路）。"

def check_aster_order_status(trade: TradeDAO, order_id: str, symbol: str) -> tuple[bool, str]:
    try:
        info = trade.get_order(symbol=symbol, order_id=int(order_id))
        if isinstance(info, dict):
            status = str(info.get("status") or "").upper()
            if status == "FILLED":
                return True, "FILLED"
            filled = Decimal(str(info.get("executedQty") or info.get("executedQuantity") or "0"))
            qty = Decimal(str(info.get("origQty") or info.get("quantity") or "0"))
            if qty > 0 and filled >= qty:
                return True, f"FILLED (filled: {filled}, total: {qty})"
            return False, f"{status or 'PENDING'} (filled: {filled}, total: {qty})"
        return False, "UNKNOWN"
    except Exception as e:
        error_msg = str(e)
        logger.debug(f"查询Aster合约订单 {order_id} 时发生错误: {e}")
        return False, f"ERROR: {error_msg}"

def get_next_funding_time() -> datetime:
    now = datetime.now(timezone.utc)
    hour = now.hour
    if hour < 8:
        next_hour = 8
    elif hour < 16:
        next_hour = 16
    else:
        next_hour = 24
    next_funding = now.replace(hour=next_hour % 24, minute=0, second=0, microsecond=0)
    if next_hour == 24:
        next_funding += timedelta(days=1)
    return next_funding

def should_stop_for_funding(stop_before_minutes: int = 5) -> tuple[bool, str]:
    now = datetime.now(timezone.utc)
    next_funding = get_next_funding_time()
    time_to_funding = next_funding - now
    if time_to_funding.total_seconds() <= stop_before_minutes * 60:
        minutes_left = int(time_to_funding.total_seconds() / 60)
        seconds_left = int(time_to_funding.total_seconds() % 60)
        return True, f"距离资金费率时间 {next_funding.strftime('%H:%M')} UTC 还有 {minutes_left}分{seconds_left}秒"
    return False, f"距离资金费率时间 {next_funding.strftime('%H:%M')} UTC 还有 {int(time_to_funding.total_seconds()/60)}分钟"

def emergency_flatten_bp(bp_markets: MarketsDAO, bp_orders: OrderDAO, bp_symbol: str,
                         side_opened: str, quantity: str,
                         price_increment: Decimal, price_decimals: int,
                         cross_pct: Decimal):
    last = get_bp_last_price(bp_markets, bp_symbol)
    if side_opened == "Ask":
        px_raw = last * (Decimal("1") + cross_pct)
        side_flat = "Bid"
    else:
        px_raw = last * (Decimal("1") - cross_pct)
        side_flat = "Ask"
    px = floor_to_increment(px_raw, price_increment)
    px_str = format(px, f".{price_decimals}f")
    logger.info(f"[EMERGENCY] 嘗試 BP {side_flat} {quantity} @ {px_str}（last={last}，cross={cross_pct*Decimal('100')}%）做回撤")
    try:
        resp = place_bp_limit_order(bp_orders, bp_symbol, side_flat, px_str, quantity)
        logger.info(f"[EMERGENCY] 回撤下單回執：{resp}")
    except Exception as e:
        logger.error(f"[EMERGENCY] 回撤下單失敗：{e}")

def execute_hedge_cycle(bp_markets, bp_orders, aster_trade, bp_symbol, aster_symbol,
                        quantity, offset_percent, price_increment, price_decimals,
                        first_wait_seconds, recv_window, cycle_count, trade_cfg):
    logger.info(f"[Cycle {cycle_count}] 开始执行对冲策略")
    leg1_is_short = random.choice([True, False])
    max_slippage_percent = Decimal(str(trade_cfg.get("max_slippage_percent", 0.5))) / Decimal("100")

    def execute_leg(is_short: bool, leg_num: str):
        side = "Ask" if is_short else "Bid"
        opposite_side = "BUY" if is_short else "SELL"
        try:
            last = get_bp_last_price(bp_markets, bp_symbol)
            px_raw = last * (Decimal("1") + (offset_percent if is_short else -offset_percent))
            px = floor_to_increment(px_raw, price_increment)
            px_str = format(px, f".{price_decimals}f")
            logger.info(f"[Leg{leg_num}] BP 限价{'做空' if is_short else '做多'}价: {px_str} (基于最新价 {last})，symbol={bp_symbol}")
            if abs((Decimal(px_str) - last) / last) > max_slippage_percent:
                logger.warning(f"[Leg{leg_num}] 價格偏移 {abs((Decimal(px_str) - last) / last)*100:.2f}% 超過最大滑點 {max_slippage_percent*100}%，跳過")
                return False
            resp = place_bp_limit_order(bp_orders, bp_symbol, side, px_str, quantity)
            logger.info(f"[Leg{leg_num}] BP {'做空' if is_short else '做多'}下单回执: {resp}")
            order_id = extract_bp_order_id(resp)
            if not order_id:
                raise RuntimeError("无法解析 BP 订单ID")
            filled = False
            monitor_start = time.time()
            retry_count = 0
            max_retries = 20
            logger.info(f"[Leg{leg_num}] 开始监控 BP {'做空' if is_short else '做多'}订单 {order_id}...")
            while not filled and retry_count <= max_retries:
                elapsed = int(time.time() - monitor_start)
                status_result, status_info = check_bp_order_status_alternative(bp_orders, order_id, bp_symbol)
                if status_result is True:
                    filled = True
                    logger.info(f"[Leg{leg_num}] BP {'做空' if is_short else '做多'}订单 {order_id} 已成交！总耗时 {elapsed} 秒，状态: {status_info}")
                    break
                elif status_result is None:
                    logger.info(f"[Leg{leg_num}] 订单 {order_id} 查询返回 NotFound，保守視為可能成交，嘗試對沖...")
                    filled = True
                    break
                if elapsed > 0 and elapsed % 10 == 0 and retry_count < max_retries:
                    logger.info(f"[Leg{leg_num}] 已等待 {elapsed} 秒，取消当前订单并重新挂单...")
                    try:
                        _ = cancel_bp_order(bp_orders, order_id, bp_symbol)
                        logger.info(f"[Leg{leg_num}] 订单 {order_id} 已取消")
                    except Exception as e:
                        logger.warning(f"[Leg{leg_num}] 取消失败: {e}")
                        status_result2, _ = check_bp_order_status_alternative(bp_orders, order_id, bp_symbol)
                        if status_result2 is None:
                            logger.info(f"[Leg{leg_num}] 取消失败但订单可能已成交，继续对冲")
                            filled = True
                            break
                    last = get_bp_last_price(bp_markets, bp_symbol)
                    px_raw = last * (Decimal("1") + (offset_percent if is_short else -offset_percent))
                    px = floor_to_increment(px_raw, price_increment)
                    px_str = format(px, f".{price_decimals}f")
                    logger.info(f"[Leg{leg_num}] 重新挂单，最新价: {last}，挂单价: {px_str}")
                    resp = place_bp_limit_order(bp_orders, bp_symbol, side, px_str, quantity)
                    logger.info(f"[Leg{leg_num}] BP 重挂{'做空' if is_short else '做多'}回执: {resp}")
                    order_id = extract_bp_order_id(resp)
                    if not order_id:
                        raise RuntimeError("无法解析重挂后的 BP 订单ID")
                    retry_count += 1
                    logger.info(f"[Leg{leg_num}] 第 {retry_count} 次重挂完成，继续监控订单 {order_id}...")
                time.sleep(1)
            if filled:
                logger.info(f"[Leg{leg_num}] BP {'做空' if is_short else '做多'}已（或可能已）成交，ASTER合约 市价{opposite_side.lower()}对冲...")
                ok, resp = safe_aster_market(aster_trade, aster_symbol, opposite_side, quantity, recv_window)
                if not ok:
                    logger.warning(f"[Leg{leg_num}] ASTER合约对冲失敗（{opposite_side}）：{resp} → 嘗試 BP 緊急回撤")
                    try:
                        emergency_flatten_bp(bp_markets, bp_orders, bp_symbol, side, quantity, price_increment, price_decimals, cross_pct=Decimal(str(trade_cfg.get("max_slippage_percent", 0.5))) / Decimal("100"))
                    except Exception as e:
                        logger.error(f"[Leg{leg_num}] 緊急回撤也失敗：{e}")
                else:
                    logger.info(f"[Leg{leg_num}] Aster 對沖回執: {resp}")
                    if isinstance(resp, dict) and "orderId" in resp:
                        aster_order_id = str(resp["orderId"])
                        aster_filled, aster_status = check_aster_order_status(aster_trade, aster_order_id, aster_symbol)
                        logger.info(f"[Leg{leg_num}] Aster 對沖狀態: {aster_status}")
            else:
                logger.warning(f"[Leg{leg_num}] 警告：BP {'做空' if is_short else '做多'}在 {max_retries} 次重试后仍未成交，跳过对冲。")
            return filled
        except Exception as e:
            logger.error(f"[Leg{leg_num}] 异常: {e}")
            return False

    # 執行第一腿
    execute_leg(leg1_is_short, "1")
    # 隨機持倉時間
    between_legs_sleep = pick_seconds(trade_cfg, "between_legs_sleep", "hold_time_min", "hold_time_max", "jitter_seconds")
    logger.info(f"休眠 {between_legs_sleep} 秒...")
    time.sleep(between_legs_sleep)
    # 執行第二腿（相反方向）
    execute_leg(not leg1_is_short, "2")

def main():
    if len(sys.argv) < 2:
        print("用法: python scripts/hedge_bp_futures_loop.py config/hedge_futures_<coin>.yaml")
        sys.exit(1)
    cfg = load_config(sys.argv[1])
    bp_cfg = cfg["bp"]
    aster_cfg = cfg["aster"]
    trade_cfg = cfg.get("trade", {})
    bp_client = BackpackClient(
        api_public_key_b64=bp_cfg["api_public_key_b64"],
        api_secret_key_b64=bp_cfg["api_secret_key_b64"],
        base_url=bp_cfg.get("base_url", "https://api.backpack.exchange"),
        debug=bool(bp_cfg.get("debug", False)),
        default_window_ms=int(bp_cfg.get("window", 5000)),
    )
    bp_markets = MarketsDAO(bp_client)
    bp_orders = OrderDAO(bp_client)
    bp_symbol = bp_cfg.get("symbol", "ETH_USDC_PERP")
    aster_client = AsterFuturesClient(
        api_key=aster_cfg["api_key"],
        api_secret=aster_cfg["api_secret"],
        base_url=aster_cfg.get("base_url", "https://fapi.asterdex.com"),
        debug=bool(aster_cfg.get("debug", False)),
    )
    aster_trade = TradeDAO(aster_client)
    aster_symbol = aster_cfg.get("symbol", "ETHUSDT")
    recv_window = int(aster_cfg.get("recv_window", 5000))
    offset_percent = Decimal(str(trade_cfg.get("offset_percent", 0.2))) / Decimal("100")
    first_wait_seconds = int(trade_cfg.get("first_wait_seconds", 10))
    stop_before_funding_minutes = int(trade_cfg.get("stop_before_funding_minutes", 5))
    min_decimals = 2 if "ETH" in bp_symbol.upper() else 4
    try:
        _ = bp_markets.market(bp_symbol)
    except Exception:
        base_hint = bp_symbol.split("_")[0]
        want_perp = any(x in bp_symbol.upper() for x in ["PERP", "-PERP"])
        actual = resolve_symbol(bp_markets, bp_symbol, base_hint=base_hint, want_perp=want_perp)
        if actual != bp_symbol:
            logger.info(f"提示: 交易对 {bp_symbol} 无效，自动使用 {actual}")
            bp_symbol = actual
    price_increment, price_decimals = get_bp_price_increment_and_decimals(bp_markets, bp_symbol, debug=bp_client.debug)
    logger.info("=" * 60)
    logger.info(f"开始循环对冲策略 (BP + Aster合约, 币种: {bp_symbol})")
    logger.info("=" * 60)
    cycle_count = 0
    while True:
        cycle_count += 1
        logger.info(f"\n[Cycle {cycle_count}] 开始新一轮对冲策略")
        quantity = pick_quantity(trade_cfg, min_decimals=min_decimals)
        time.sleep(first_wait_seconds)
        stop_now, reason = should_stop_for_funding(stop_before_funding_minutes)
        logger.info(f"[Cycle {cycle_count}] {reason}")
        if stop_now:
            logger.info("[Risk] 資金費率临近，暫停本輪。")
            cycle_sleep = pick_seconds(trade_cfg, "cycle_sleep", "cycle_sleep_min", "cycle_sleep_max", "jitter_seconds")
            time.sleep(cycle_sleep)
            continue
        execute_hedge_cycle(
            bp_markets, bp_orders, aster_trade, bp_symbol, aster_symbol,
            quantity, offset_percent, price_increment, price_decimals,
            first_wait_seconds, recv_window, cycle_count, trade_cfg
        )
        cycle_sleep = pick_seconds(trade_cfg, "cycle_sleep", "cycle_sleep_min", "cycle_sleep_max", "jitter_seconds")
        logger.info(f"[Cycle {cycle_count}] 完成，等待 {cycle_sleep} 秒后开始下一轮...")
        time.sleep(cycle_sleep)

if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        logger.info("收到中斷信號，退出程式")
        sys.exit(0)
    except Exception as e:
        logger.error(f"程式異常終止：{e}")
        sys.exit(1)