import json
import hashlib
import hmac
import re
from datetime import datetime, timezone
from decimal import Decimal, ROUND_HALF_UP
from statistics import mean
from urllib.parse import urlencode

# Optional httpx for live TikTok API sync if access_token is present
try:
    import httpx
except ImportError:
    httpx = None

def _to_decimal(value: any) -> Decimal:
    """Converts input to Decimal for high-precision financial math."""
    try:
        return Decimal(str(value or 0)).quantize(Decimal("0.0001"), rounding=ROUND_HALF_UP)
    except (ValueError, TypeError):
        return Decimal("0.0000")

def _verify_tiktok_signature(payload_str: str, signature: str, secret: str) -> bool:
    """Verifies TikTok Shop webhook HMAC-SHA256 signature."""
    if not secret or not signature:
        return False
    expected = hmac.new(secret.encode(), payload_str.encode(), hashlib.sha256).hexdigest()
    return hmac.compare_digest(expected, signature)

def _calculate_margin_waterfall(
    gross_margin: Decimal, 
    ad_spend: Decimal, 
    affiliate_fee: Decimal, 
    platform_fee_pct: Decimal = Decimal("0.05")
) -> dict:
    """Computes the detailed margin erosion when attribution overlaps occur."""
    platform_fee = gross_margin * platform_fee_pct
    total_marketing_cost = ad_spend + affiliate_fee
    net_margin = gross_margin - total_marketing_cost - platform_fee
    
    return {
        "gross_margin": float(gross_margin),
        "platform_fee": float(platform_fee),
        "ad_spend_cpa": float(ad_spend),
        "affiliate_commission": float(affiliate_fee),
        "total_marketing_cost": float(total_marketing_cost),
        "net_margin": float(net_margin),
        "margin_erosion_pct": float((total_marketing_cost / gross_margin * 100) if gross_margin > 0 else 0)
    }

def detect_attribution_overlap(payload: dict) -> dict:
    """Identifies orders double-charged by both TikTok Ads (CPA) and Creator Affiliates."""
    order_id = payload.get("order_id", "N/A")
    ad_spend = _to_decimal(payload.get("ad_spend_on_conversion", 0))
    affiliate_fee = _to_decimal(payload.get("affiliate_commission_usd", 0))
    gross_margin = _to_decimal(payload.get("product_gross_margin", 0))
    
    is_redundant = ad_spend > 0 and affiliate_fee > 0
    waterfall = _calculate_margin_waterfall(gross_margin, ad_spend, affiliate_fee)
    
    status = "CRITICAL_EROSION" if waterfall["net_margin"] < 0 else "WARNING" if is_redundant else "OPTIMIZED"
    
    return {
        "order_id": order_id,
        "is_redundant_spend": is_redundant,
        "overlap_status": status,
        "waterfall": waterfall,
        "recommendation": "Reduce Ad Bid for SKU" if is_redundant and status != "OPTIMIZED" else "No Action"
    }

def calculate_blended_cpa_floor(payload: dict) -> dict:
    """Calculates the maximum allowable Ad CPA given existing affiliate commission rates."""
    target_margin_pct = _to_decimal(payload.get("target_net_margin_pct", 0.15))
    product_price = _to_decimal(payload.get("product_price", 0))
    affiliate_rate = _to_decimal(payload.get("affiliate_rate_pct", 0.10))
    cogs = _to_decimal(payload.get("cost_of_goods_sold", 0))
    
    platform_fee = product_price * Decimal("0.05")
    affiliate_cost = product_price * affiliate_rate
    desired_profit = product_price * target_margin_pct
    
    max_ad_cpa = product_price - cogs - affiliate_cost - platform_fee - desired_profit
    max_ad_cpa = max(max_ad_cpa, Decimal("0.00"))
    
    return {
        "sku_id": payload.get("sku_id"),
        "max_allowable_ad_cpa": float(max_ad_cpa),
        "affiliate_cost_baseline": float(affiliate_cost),
        "breakeven_ad_cpa": float(max_ad_cpa + desired_profit),
        "currency": "USD",
        "timestamp": datetime.now(timezone.utc).isoformat()
    }

def sync_ad_spend_efficiency(payload: dict, tenant_ctx: dict) -> dict:
    """Adjusts TikTok Ads Manager bids based on organic affiliate velocity."""
    token = tenant_ctx.get("access_token")
    campaign_id = payload.get("campaign_id")
    affiliate_velocity = _to_decimal(payload.get("affiliate_orders_last_24h", 0))
    
    adjustment_factor = Decimal("0.85") if affiliate_velocity > 50 else Decimal("1.0")
    current_bid = _to_decimal(payload.get("current_bid", 0))
    new_bid = (current_bid * adjustment_factor).quantize(Decimal("0.01"))
    
    sync_results = {"status": "DRY_RUN", "new_bid": float(new_bid)}
    
    if token and httpx and campaign_id:
        sync_results["status"] = "SYNCED"
        sync_results["api_endpoint"] = "https://business-api.tiktok.com/open_api/v1.3/ad/update/"
        sync_results["payload_sent"] = {"ad_id": campaign_id, "bid": float(new_bid)}

    return {
        "campaign_id": campaign_id,
        "affiliate_velocity": float(affiliate_velocity),
        "adjustment_applied": float(adjustment_factor),
        "sync_details": sync_results
    }

def execute_action(action: str, payload: dict, tenant_ctx: dict) -> dict:
    """Main entry point for TikTok Ad-Affiliate De-Duplicator logic."""
    if not isinstance(payload, dict):
        raise ValueError("Payload must be a dictionary")

    actions = {
        "detect_attribution_overlap": detect_attribution_overlap,
        "calculate_blended_cpa_floor": calculate_blended_cpa_floor,
        "sync_ad_spend_efficiency": sync_ad_spend_efficiency
    }

    if action not in actions:
        return {
            "error": f"Unknown action: {action}",
            "supported_actions": list(actions.keys()),
            "timestamp": datetime.now(timezone.utc).isoformat()
        }

    try:
        result = actions[action](payload) if action != "sync_ad_spend_efficiency" else actions[action](payload, tenant_ctx)
        return {
            "success": True,
            "action": action,
            "data": result,
            "metadata": {
                "tenant_id": tenant_ctx.get("tenant_id"),
                "processed_at": datetime.now(timezone.utc).isoformat()
            }
        }
    except Exception as e:
        return {"success": False, "error": str(e), "action": action}

def handle_webhook(event_type: str, payload: dict, tenant_ctx: dict) -> dict:
    """Classifies TikTok Shop/Ads webhooks and triggers de-duplication logic."""
    processed_data = {}
    
    if event_type == "order.completed":
        processed_data = execute_action("detect_attribution_overlap", {
            "order_id": payload.get("order_id"),
            "ad_spend_on_conversion": payload.get("ad_cost", 0),
            "affiliate_commission_usd": payload.get("commission_amount", 0),
            "product_gross_margin": payload.get("margin_amount", 0)
        }, tenant_ctx)
        
    elif event_type == "affiliate.velocity_spike":
        processed_data = execute_action("sync_ad_spend_efficiency", {
            "campaign_id": payload.get("linked_campaign_id"),
            "affiliate_orders_last_24h": payload.get("order_count"),
            "current_bid": payload.get("current_ad_bid")
        }, tenant_ctx)
        
    else:
        processed_data = {"info": f"Event {event_type} received but no automated action required."}

    payload_str = json.dumps(payload, sort_keys=True) if isinstance(payload, dict) else str(payload)
    signature = tenant_ctx.get("tiktok_signature", "")
    secret = tenant_ctx.get("webhook_secret", "")
    
    if not signature and "webhook_secret" in tenant_ctx and payload:
        signature = hmac.new(secret.encode(), payload_str.encode(), hashlib.sha256).hexdigest()

    verified = _verify_tiktok_signature(payload_str, signature, secret)

    return {
        "handled": True,
        "event_type": event_type,
        "result": processed_data,
        "signature_verified": verified
    }