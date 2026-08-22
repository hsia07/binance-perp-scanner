from gmgn_early_radar.config import RadarConfig
from gmgn_early_radar.security import final_security_check


def test_final_security_clean_base_token_passes():
    result = final_security_check("base", {
        "is_honeypot": "no",
        "open_source": "yes",
        "owner_renounced": "unknown",
        "buy_tax": "0",
        "sell_tax": "0.01",
        "rug_ratio": "0.05",
        "top_10_holder_rate": "0.30",
        "bundler_trader_amount_rate": "0.03",
        "rat_trader_amount_rate": "0.04",
    }, RadarConfig())
    assert result["passed"] is True
    assert result["reject_reasons"] == []


def test_final_security_honeypot_and_high_tax_veto_a_alert():
    result = final_security_check("base", {
        "is_honeypot": "yes",
        "open_source": "yes",
        "buy_tax": "0.15",
        "sell_tax": "0.20",
        "rug_ratio": "0.05",
        "top_10_holder_rate": "0.30",
    }, RadarConfig())
    assert result["passed"] is False
    assert "security_honeypot" in result["reject_reasons"]
    assert "security_buy_tax" in result["reject_reasons"]
    assert "security_sell_tax" in result["reject_reasons"]


def test_final_security_sol_explicit_unrenounced_authority_vetoes():
    result = final_security_check("sol", {
        "renounced_mint": False,
        "renounced_freeze_account": False,
        "rug_ratio": "0.05",
        "top_10_holder_rate": "0.30",
    }, RadarConfig())
    assert result["passed"] is False
    assert "security_mint_not_renounced" in result["reject_reasons"]
    assert "security_freeze_not_renounced" in result["reject_reasons"]
