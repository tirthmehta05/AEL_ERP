"""Party Job No. / Drawing No. is one value per sales order."""
from datetime import date
from unittest.mock import MagicMock, patch

import pandas as pd
import pytest

with patch('config.settings', MagicMock()), \
     patch('src.shared.integrations.google_drive_service.google_drive_service', MagicMock()):
    from src.data_entry.service.sales_order_service import SalesOrderService
    from src.data_entry.models.sales_order_models import SalesOrderRequest, DesignDetail


@pytest.fixture
def service():
    svc = SalesOrderService("", "", "")
    svc.google_service = MagicMock()
    svc.rm_used_service = MagicMock()
    svc.spreadsheet_id = "sheet"
    svc.google_service.get_worksheet_data.return_value = pd.DataFrame({"Job Card": ["N-10"]})
    svc.google_service.append_row_mapped_to_headers.return_value = True
    svc.google_service.insert_row_before_last.return_value = True
    return svc


def _design(**kw):
    return DesignDetail(**{"width": 38, "length": 113, "sets": 1, "type": "CRNO TL", "thk": 0.5,
                           "hole": "Plain", "pcs": 10, **kw})


def _request(party_job_no, designs):
    return SalesOrderRequest(
        order_date=date(2026, 12, 23), po_no="13529/13530", party_job_no=party_job_no, party_name="P",
        delivery_date=date(2026, 12, 29), job_card_number="", hole_size=16, number_of_cores=0,
        rate_per_kg=100, designs=designs,
    )


def test_save_writes_party_job_no_once_to_jc_and_onto_every_design_row(service):
    # Designs added before the header was edited carry a stale value; the header wins.
    request = _request("4654-0000-00-05", [_design(party_job_no="old"), _design()])
    assert service.save_sales_order(request) is True

    args = service.google_service.append_row_mapped_to_headers.call_args.args
    assert args[1] == "Sales Order-JC"
    assert args[4] == {"party_job_no": "4654-0000-00-05"}
    assert '"party_job_no": "4654-0000-00-05"' in args[3][10]  # designs_json

    flat_rows = service.google_service.insert_row_before_last.call_args.args[2]
    assert [row[3] for row in flat_rows] == ["4654-0000-00-05", "4654-0000-00-05"]


def test_blank_party_job_no_is_saved_blank(service):
    assert service.save_sales_order(_request(None, [_design(party_job_no="old")])) is True
    assert service.google_service.append_row_mapped_to_headers.call_args.args[4] == {"party_job_no": ""}
    assert service.google_service.insert_row_before_last.call_args.args[2][0][3] is None


@pytest.mark.parametrize("jc, designs, expected", [
    ({"party_job_no": " DRG-1 "}, [{"party_job_no": "old"}], "DRG-1"),         # JC column wins
    ({"party_job_no": float("nan")}, [{"party_job_no": None}, {"party_job_no": "D-2"}], "D-2"),  # legacy order
    ({}, [{"party_job_no": "N-7001", "hole": "Ready Entry"}], None),           # card number, not the party's
    ({"party_job_no": ""}, [], None),
])
def test_order_party_job_no(jc, designs, expected):
    assert SalesOrderService.order_party_job_no(jc, designs) == expected


def test_update_gives_new_designs_the_order_party_job_no(service):
    service.google_service.update_cell_by_key.return_value = True
    service.google_service.delete_rows_by_key.return_value = True
    designs = [_design(party_job_no="DRG-1"), _design()]  # second one added on the Update page

    assert service.update_sales_order_designs("N-10", designs, {"party_job_no": ""}) is True
    flat_rows = service.google_service.insert_row_before_last.call_args.args[2]
    assert [row[3] for row in flat_rows] == ["DRG-1", "DRG-1"]
