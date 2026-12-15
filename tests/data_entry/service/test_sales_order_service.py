"""Sales order saves write two sheets; a failure between them must not leave half an order."""
from datetime import date
from unittest.mock import MagicMock, patch

import pandas as pd
import pytest

with patch('config.settings', MagicMock()), \
     patch('src.shared.integrations.google_drive_service.google_drive_service', MagicMock()):
    from src.data_entry.service.sales_order_service import SalesOrderService
    from src.data_entry.models.sales_order_models import SalesOrderRequest, DesignDetail


def _sheets(sales_order_jobs, jc_jobs):
    frames = {
        "Sales Order": pd.DataFrame({"Job Card": sales_order_jobs}),
        "Sales Order-JC": pd.DataFrame({"job_card_number": jc_jobs, "po_no": [""] * len(jc_jobs),
                                        "party_name": [""] * len(jc_jobs)}),
    }
    return lambda _sid, name, header_row=1, **_: frames[name]


@pytest.fixture
def service():
    svc = SalesOrderService("", "", "")
    svc.google_service = MagicMock()
    svc.rm_used_service = MagicMock()
    svc.spreadsheet_id = "sheet"
    return svc


def _request():
    return SalesOrderRequest(
        order_date=date(2026, 12, 14), po_no=None, party_name="P", delivery_date=date(2026, 12, 16),
        job_card_number="", hole_size=0, number_of_cores=0, rate_per_kg=101,
        designs=[DesignDetail(width=38, length=113, sets=1, type="CRNO TL", thk=0.5, hole="Plain", pcs=10)],
    )


def test_next_number_counts_job_cards_only_in_jc_sheet(service):
    # N-7141 reached 'Sales Order-JC' but not 'Sales Order'; it must not be handed out again.
    service.google_service.get_worksheet_data.side_effect = _sheets(["N-7139", "N-7140", "test"], ["N-7140", "N-7141"])
    assert service.generate_sequential_job_card_number("CRNO TL") == "N-7142"


def test_next_number_ignores_other_prefixes(service):
    service.google_service.get_worksheet_data.side_effect = _sheets(["N-10", "G-99"], ["RM-500"])
    assert service.generate_sequential_job_card_number("CRNO TL") == "N-11"


def test_failed_design_insert_rolls_back_jc_row(service):
    service.google_service.get_worksheet_data.side_effect = _sheets(["N-7140"], ["N-7140"])
    service.google_service.append_data.return_value = True
    service.google_service.insert_row_before_last.return_value = False
    service.google_service.client.open_by_key.return_value.worksheet.return_value.findall.return_value = []
    service.google_service.delete_rows_by_key.return_value = True

    assert service.save_sales_order(_request()) is False
    service.google_service.delete_rows_by_key.assert_called_once_with(
        "sheet", "Sales Order-JC", key_value="N-7141", key_column_index=4)


def test_insert_that_landed_despite_error_is_not_rolled_back(service):
    service.google_service.get_worksheet_data.side_effect = _sheets(["N-7140"], ["N-7140"])
    service.google_service.append_data.return_value = True
    service.google_service.insert_row_before_last.return_value = False
    service.google_service.client.open_by_key.return_value.worksheet.return_value.findall.return_value = [MagicMock()]

    assert service.save_sales_order(_request()) is True
    service.google_service.delete_rows_by_key.assert_not_called()
