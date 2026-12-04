from conftest import order


def test_partner_b_schema_drift_strict_contract_fails(gateway):
    send, _ = gateway
    response = send(order("partner-b", amount_cents="1999.00"), "partner-b")
    assert (response.status_code, response.json()["routed_to"]) == (200, "raw")


def test_partner_a_hmac_signature_mismatch_fails(gateway):
    send, _ = gateway
    response = send(order(), key="streamguard-demo-retired-partner-a-only")
    assert response.status_code == 200
