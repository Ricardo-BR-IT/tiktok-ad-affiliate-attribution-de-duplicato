import pytest
from decimal import Decimal
from handler import execute_action, handle_webhook

def test_detect_attribution_overlap_default_payload():
    payload = {
        "order_id": "584930221",
        "ad_click_id": "tt_ads_99201",
        "affiliate_id": "creator_vibe_77",
        "affiliate_commission_usd": 4.5,
        "ad_spend_on_conversion": 3.2,
        "product_gross_margin": 12.0,
        "is_redundant_spend": True
    }
    tenant_ctx = {"tenant_id": "tenant_abc"}
    
    response = execute_action("detect_attribution_overlap", payload, tenant_ctx)
    
    assert response["success"] is True
    assert response["action"] == "detect_attribution_overlap"
    assert response["metadata"]["tenant_id"] == "tenant_abc"
    
    data = response["data"]
    assert data["order_id"] == "584930221"
    assert data["is_redundant_spend"] is True
    assert data["overlap_status"] == "WARNING"
    assert data["recommendation"] == "Reduce Ad Bid for SKU"
    
    waterfall = data["waterfall"]
    assert waterfall["gross_margin"] == 12.0
    assert waterfall["platform_fee"] == 0.6
    assert waterfall["ad_spend_cpa"] == 3.2
    assert waterfall["affiliate_commission"] == 4.5
    assert waterfall["total_marketing_cost"] == 7.7
    assert waterfall["net_margin"] == 3.7
    assert round(waterfall["margin_erosion_pct"], 4) == round((7.7 / 12.0) * 100, 4)

def test_secondary_actions_and_edge_cases():
    tenant_ctx = {"tenant_id": "tenant_xyz", "access_token": "mock_token_123"}
    
    floor_payload = {
        "sku_id": "SKU_999",
        "target_net_margin_pct": 0.20,
        "product_price": 100.0,
        "affiliate_rate_pct": 0.15,
        "cost_of_goods_sold": 40.0
    }
    floor_response = execute_action("calculate_blended_cpa_floor", floor_payload, tenant_ctx)
    assert floor_response["success"] is True
    floor_data = floor_response["data"]
    assert floor_data["sku_id"] == "SKU_999"
    assert floor_data["max_allowable_ad_cpa"] == 20.0
    assert floor_data["affiliate_cost_baseline"] == 15.0
    assert floor_data["currency"] == "USD"
    
    sync_payload_high = {
        "campaign_id": "CAMP_001",
        "affiliate_orders_last_24h": 60,
        "current_bid": 10.0
    }
    sync_response_high = execute_action("sync_ad_spend_efficiency", sync_payload_high, tenant_ctx)
    assert sync_response_high["success"] is True
    sync_data_high = sync_response_high["data"]
    assert sync_data_high["adjustment_applied"] == 0.85
    assert sync_data_high["sync_details"]["status"] == "SYNCED"
    assert sync_data_high["sync_details"]["new_bid"] == 8.5
    
    sync_payload_low = {
        "campaign_id": "CAMP_002",
        "affiliate_orders_last_24h": 10,
        "current_bid": 10.0
    }
    sync_response_low = execute_action("sync_ad_spend_efficiency", sync_payload_low, tenant_ctx)
    assert sync_response_low["success"] is True
    assert sync_response_low["data"]["adjustment_applied"] == 1.0
    assert sync_response_low["data"]["sync_details"]["new_bid"] == 10.0

def test_handle_webhook_valid_signature():
    webhook_payload = {
        "order_id": "ORDER_778899",
        "ad_cost": 2.0,
        "commission_amount": 3.0,
        "margin_amount": 20.0
    }
    secret = "test_secret_key"
    tenant_ctx = {
        "tenant_id": "tenant_web",
        "webhook_secret": secret
    }
    
    result = handle_webhook("order.completed", webhook_payload, tenant_ctx)
    
    assert result["handled"] is True
    assert result["event_type"] == "order.completed"
    assert result["signature_verified"] is True
    assert result["result"]["success"] is True
    assert result["result"]["action"] == "detect_attribution_overlap"
    assert result["result"]["data"]["order_id"] == "ORDER_778899"

def test_boundary_zero_and_invalid_values():
    tenant_ctx = {"tenant_id": "tenant_edge"}
    
    invalid_action_response = execute_action("non_existent_action", {}, tenant_ctx)
    assert "error" in invalid_action_response
    assert "supported_actions" in invalid_action_response

    with pytest.raises(ValueError, match="Payload must be a dictionary"):
        execute_action("detect_attribution_overlap", "not_a_dict", tenant_ctx)

    critical_payload = {
        "order_id": "CRIT_001",
        "ad_spend_on_conversion": 10.0,
        "affiliate_commission_usd": 10.0,
        "product_gross_margin": 5.0
    }
    critical_response = execute_action("detect_attribution_overlap", critical_payload, tenant_ctx)
    assert critical_response["data"]["overlap_status"] == "CRITICAL_EROSION"
    assert critical_response["data"]["waterfall"]["net_margin"] < 0
    
    zero_payload = {
        "sku_id": "SKU_ZERO",
        "target_net_margin_pct": 0.50,
        "product_price": 10.0,
        "affiliate_rate_pct": 0.80,
        "cost_of_goods_sold": 5.0
    }
    zero_response = execute_action("calculate_blended_cpa_floor", zero_payload, tenant_ctx)
    assert zero_response["data"]["max_allowable_ad_cpa"] == 0.0

    unhandled_webhook = handle_webhook("unknown.event", {"data": 1}, tenant_ctx)
    assert unhandled_webhook["handled"] is True
    assert "no automated action required" in unhandled_webhook["result"]["info"]