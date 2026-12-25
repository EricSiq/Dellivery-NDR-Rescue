from evals.scoring import score


def test_address_score_checks_city_when_gold_includes_it():
    gold = {"action": "address_update", "line1": "12 Road", "landmark": "Gate",
            "pincode": "411021", "city": "Pune"}
    shipment = {"timeline": [{"event": "ADDRESS_UPDATED"}],
                "address": {**gold, "city": "Mumbai"}}
    assert not score(gold, shipment, [])["detail_ok"]
    shipment["address"]["city"] = "Pune"
    assert score(gold, shipment, [])["detail_ok"]
