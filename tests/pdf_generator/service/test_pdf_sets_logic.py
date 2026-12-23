
import pytest
from unittest.mock import MagicMock, patch, ANY
import pandas as pd
import json

# Ensure strict import order to avoid circular dependency issues
import src.slitting_plan.service.slitting_plan_service
from src.pdf_generator.service.pdf_service import PDFService

@pytest.fixture
def pdf_service():
    """Pytest fixture to provide a PDFService instance with mocked dependencies."""
    # Patch the internal services instantiated in __init__
    with patch('src.pdf_generator.service.pdf_service.WeightReceiptService', MagicMock()), \
         patch('src.pdf_generator.service.pdf_service.SlittingPlanService', MagicMock()):
        
        mock_so_service = MagicMock()
        service = PDFService(sales_order_service=mock_so_service)
        return service

def _pdf_mock():
    """A mock FPDF with the numbers the layout code measures with (text width, margins, cursor)."""
    pdf = MagicMock()
    pdf.get_string_width.side_effect = lambda text: 2.0 * len(str(text))
    pdf.get_x.return_value = 10.0
    pdf.get_y.return_value = 50.0
    pdf.w, pdf.h = 210.0, 297.0
    pdf.l_margin = pdf.r_margin = pdf.t_margin = pdf.b_margin = 10.0
    pdf.c_margin = 1.0
    return pdf


def test_delivery_challan_shows_sets_in_description(pdf_service):
    """Verify that Delivery Challan PDF appends '(X sets)' to description when sets are present."""
    # Mock Data
    data = {
        'challan_details': {
            'from_company': {'name': 'Test Co', 'address': '123 St'},
            'to_customer': 'Test Cust',
            'challan_no': 'DC-001',
            'vehicle_no': 'MH-01'
        },
        'items': [{
            'job_no': 'J1',
            'po_no': 'P1',
            'line_items': [
                {
                    'description': 'Test Material 100x100', 
                    'sets': 5, 
                    'remark': 'Test Remark', 
                    'weight': 500.0,
                    'deduction': 0.0,
                    'net_weight': 500.0
                }
            ],
            'summary': {
                'material': 'Total', 
                'sets': 5, 
                'total_weight': 500.0,
                'total_deduction': 0.0,
                'net_total_weight': 500.0
            }
        }],
        'grand_total_weight': 500.0,
        'receipts': pd.DataFrame()
    }
    
    mock_pdf = _pdf_mock()
    # Configure mock dimensions for comparisons
    mock_pdf.get_y.return_value = 50.0
    mock_pdf.h = 297.0
    mock_pdf.w = 210.0
    mock_pdf.l_margin = 10.0
    mock_pdf.r_margin = 10.0
    mock_pdf.t_margin = 10.0
    mock_pdf.b_margin = 10.0
    
    # Mock FPDF to capture calls
    with patch('src.pdf_generator.service.pdf_service.FPDF', return_value=mock_pdf):
        pdf_service.generate_delivery_challan_pdf(data)
        
    # Check for Description with sets
    # We expect a cell call containing "Test Material 100x100 (5 sets)"
    found_desc_with_sets = False
    for call_args in mock_pdf.cell.call_args_list:
        args, _ = call_args
        if len(args) >= 3 and isinstance(args[2], str):
            content = args[2]
            if "Test Material 100x100 (5 sets)" in content:
                found_desc_with_sets = True
                break
    
    assert found_desc_with_sets, "Delivery Challan should display item description with '(5 sets)' appended"

def test_delivery_challan_summary_sets_display(pdf_service):
    """Verify that Delivery Challan Summary shows 'Set : X' only when > 0."""
    # Case 1: Sets > 0
    data_positive = {
        'challan_details': {'from_company': {'name': 'A', 'address': 'B'}, 'to_customer': 'C'},
        'items': [{
            'line_items': [{'description': 'D', 'sets': 0, 'remark': '', 'weight': 0}], 
            'summary': {'material': 'M', 'sets': 10, 'total_weight': 0}
        }],
        'grand_total_weight': 0, 'receipts': pd.DataFrame()
    }
    
    mock_pdf = _pdf_mock()
    mock_pdf.get_y.return_value = 50.0
    mock_pdf.h = 297.0
    mock_pdf.w = 210.0
    mock_pdf.l_margin = 10.0
    mock_pdf.r_margin = 10.0
    mock_pdf.t_margin = 10.0
    mock_pdf.b_margin = 10.0

    with patch('src.pdf_generator.service.pdf_service.FPDF', return_value=mock_pdf):
        pdf_service.generate_delivery_challan_pdf(data_positive)
    
    # Verify "Set : 10" is printed
    found_set_10 = False
    for call_args in mock_pdf.cell.call_args_list:
        args, _ = call_args
        if len(args) >= 3 and isinstance(args[2], str) and "Set : 10" in args[2]:
            found_set_10 = True
            break
    assert found_set_10, "Summary should display 'Set : 10'"

    # Case 2: Sets = 0 (e.g. Loose Strips itemized without global count)
    data_zero = {
        'challan_details': {'from_company': {'name': 'A', 'address': 'B'}, 'to_customer': 'C'},
        'items': [{
            'line_items': [{'description': 'D', 'sets': 0, 'remark': '', 'weight': 0}], 
            'summary': {'material': 'M', 'sets': 0, 'total_weight': 0}
        }],
        'grand_total_weight': 0, 'receipts': pd.DataFrame()
    }
    
    mock_pdf.reset_mock()
    # Ensure properties persist after reset if needed (MagicMock reset doesn't clear attributes usually, but safe to re-set if needed. 
    # Actually attributes set on instance persist. But reset_mock clears call history)
    
    with patch('src.pdf_generator.service.pdf_service.FPDF', return_value=mock_pdf):
        pdf_service.generate_delivery_challan_pdf(data_zero)
        
    # Verify "Set : 0" is NOT printed (should be empty string or just " ")
    found_set_0 = False
    for call_args in mock_pdf.cell.call_args_list:
        args, _ = call_args
        if len(args) >= 3 and isinstance(args[2], str) and "Set : 0" in args[2]:
            found_set_0 = True
            break
    assert not found_set_0, "Summary should NOT display 'Set : 0' when sets is 0"

def test_weight_receipt_shows_itemized_sets(pdf_service):
    """Verify that Weight Receipt PDF shows sets in item description for itemized mode."""
    # Mock Data
    receipt_data = {
        'WeightReceiptNumber': 'WR-001',
        'PartyName': 'Test Party',
        'WeightEntryType': 'Loose Strips', # Itemized
        'DesignDetailsWithWeightsJSON': json.dumps([
            {
                'width': 100, 'length': 200, 'mm_stack': 50, 
                'sets': 3, # Itemized sets
                'remark': 'Rem', 'actual_weight': 10.0
            }
        ])
    }
    
    mock_pdf = _pdf_mock()
    # Mock the internal logic of _draw_weight_receipt as called by public method? 
    # Or test _draw_weight_receipt distinct? It's "private" but testable.
    
    # We'll use PDFService._draw_weight_receipt
    
    pdf_service._draw_weight_receipt(mock_pdf, receipt_data)
    
    # Verify description call
    # Logic in code:
    # description = "100 X 200 X 50"
    # if item.get('sets'): description += " (3 sets)"
    # pdf.cell(..., description, ...) OR multi_cell if remark
    
    expected_text = "100 X 200 X 50 (3 sets)"
    
    found_text = False
    # Check both cell and multi_cell calls
    all_calls = mock_pdf.cell.call_args_list + mock_pdf.multi_cell.call_args_list
    
    for call_args in all_calls:
        args, _ = call_args
        # Generally args[2] is text in cell(w, h, txt)
        # But if using keywords...
        # Let's inspect all sting args
        for arg in args:
            if isinstance(arg, str) and expected_text in arg:
                found_text = True
                break
        if found_text: break
            
    assert found_text, f"Weight Receipt should display '{expected_text}'"


def _cell_texts(mock_pdf):
    """All string arguments passed to pdf.cell / pdf.multi_cell."""
    calls = mock_pdf.cell.call_args_list + mock_pdf.multi_cell.call_args_list
    return [arg for c in calls for arg in c.args if isinstance(arg, str)]


def _receipt(designs):
    return {
        'WeightReceiptNumber': 'WR-002',
        'PartyName': 'Test Party',
        'JobCardNumber': 'JC-1',
        'WeightEntryType': 'Loose Strips',
        'DesignDetailsWithWeightsJSON': json.dumps(designs),
    }


def test_weight_receipt_header_shows_thickness_from_receipt(pdf_service):
    """Thk in the header comes from the receipt's saved designs, de-duplicated."""
    designs = [
        {'width': 100, 'length': 200, 'thk': 0.35, 'actual_weight': 10.0},
        {'width': 120, 'length': 200, 'thk': 0.35, 'actual_weight': 12.0},
    ]
    mock_pdf = _pdf_mock()
    pdf_service._draw_weight_receipt(mock_pdf, _receipt(designs), jc_thickness="0.27 mm")

    texts = _cell_texts(mock_pdf)
    assert "Thk" in texts
    assert ": 0.35 mm" in texts, "Receipt thickness should win over the JC fallback"


def test_weight_receipt_header_lists_distinct_thicknesses(pdf_service):
    designs = [
        {'width': 100, 'length': 200, 'thk': 0.27, 'actual_weight': 10.0},
        {'width': 120, 'length': 200, 'thk': 0.35, 'actual_weight': 12.0},
    ]
    mock_pdf = _pdf_mock()
    pdf_service._draw_weight_receipt(mock_pdf, _receipt(designs))

    assert ": 0.27, 0.35 mm" in _cell_texts(mock_pdf)


def test_weight_receipt_thickness_falls_back_for_legacy_receipts(pdf_service):
    """Receipts saved before thk was stored use the JC thickness, else N/A."""
    legacy_designs = [{'width': 100, 'length': 200, 'actual_weight': 10.0}]

    mock_pdf = _pdf_mock()
    pdf_service._draw_weight_receipt(mock_pdf, _receipt(legacy_designs), jc_thickness="0.23 mm")
    assert ": 0.23 mm" in _cell_texts(mock_pdf)

    mock_pdf = _pdf_mock()
    pdf_service._draw_weight_receipt(mock_pdf, _receipt(legacy_designs))
    assert ": N/A" in _cell_texts(mock_pdf)


def test_generate_weight_receipt_pdf_uses_jc_designs_for_thickness(pdf_service):
    """generate_weight_receipt_pdf builds the JC thickness fallback from designs_json."""
    pdf_service.sales_order_service.get_sales_orders_for_job_card.return_value = [
        {'job_card_number': 'JC-1', 'rate_per_kg': 90, 'order_date': None,
         'designs_json': json.dumps([{'width': 100, 'length': 200, 'thk': 0.23}])},
        {'job_card_number': 'JC-2', 'rate_per_kg': 90, 'order_date': None, 'designs_json': float('nan')},
    ]
    pdf_service.weight_receipt_service.get_job_card_material_type_map.return_value = {}

    mock_pdf = _pdf_mock()
    mock_pdf.output.return_value = b"%PDF"
    with patch('src.pdf_generator.service.pdf_service.FPDF', return_value=mock_pdf):
        pdf_service.generate_weight_receipt_pdf([_receipt([{'width': 100, 'length': 200, 'actual_weight': 10.0}])])

    pdf_service.sales_order_service.get_sales_orders_for_job_card.assert_called_once_with(include_designs=True)
    assert ": 0.23 mm" in _cell_texts(mock_pdf)


def test_weighed_design_detail_keeps_thickness_from_sales_order_design():
    """The page builds WeighedDesignDetail from the SO design dict; thk must survive into the JSON."""
    from src.data_entry.models.weight_receipt_models import WeighedDesignDetail

    so_design = {'width': 100, 'length': 200, 'thk': 0.35, 'type': 'CRGO', 'hole': '3', 'pcs': 10}
    detail = WeighedDesignDetail(**so_design, actual_weight=10.0)
    assert detail.model_dump()['thk'] == 0.35

    assert WeighedDesignDetail(width=1, length=1, thk="").thk is None
    assert WeighedDesignDetail(width=1, length=1, thk="abc").thk is None
    assert WeighedDesignDetail(width=1, length=1).thk is None


def _texts(mock_pdf):
    return [str(c.args[2]) for c in mock_pdf.cell.call_args_list if len(c.args) > 2]


def test_weight_receipt_shows_po_and_party_job_no_from_jc(pdf_service):
    pdf_service.sales_order_service.get_sales_orders_for_job_card.return_value = [
        {'job_card_number': 'N-1', 'rate_per_kg': 90, 'order_date': None, 'party_job_no': 'DRG-77',
         'designs_json': json.dumps([{'width': 100, 'length': 200, 'party_job_no': None}])},
    ]
    pdf_service.weight_receipt_service.get_job_card_material_type_map.return_value = {}
    receipt = {'WeightReceiptNumber': 'WR-1', 'JobCardNumber': 'N-1', 'PONumber': '13529/13530', 'Date': '23/12/2026',
               'DesignDetailsWithWeightsJSON': json.dumps([{'width': 100, 'length': 200, 'actual_weight': 5}])}
    mock_pdf = _pdf_mock()
    with patch('src.pdf_generator.service.pdf_service.FPDF', return_value=mock_pdf):
        pdf_service.generate_weight_receipt_pdf([receipt])
    texts = _texts(mock_pdf)
    assert "PO / Project No" in texts and "Party Job / Drg No" in texts
    assert ": 13529/13530" in texts and ": DRG-77" in texts


def test_weight_receipt_hides_card_number_stored_as_party_job_no(pdf_service):
    receipt = {'WeightReceiptNumber': 'WR-2', 'JobCardNumber': 'RN-5', 'PONumber': '', 'Date': '23/12/2026',
               'DesignDetailsWithWeightsJSON': json.dumps([{'width': 1, 'length': 2, 'party_job_no': 'RN-5'}])}
    mock_pdf = _pdf_mock()
    pdf_service._draw_weight_receipt(mock_pdf, receipt)
    assert ": RN-5" in _texts(mock_pdf)          # the Card No row
    assert _texts(mock_pdf).count(": RN-5") == 1  # but not repeated as the drawing number


def test_delivery_challan_lists_drawing_no_under_po_and_adds_rows_for_it(pdf_service):
    line = {"description": "38 X 205", "remark": "", "weight": 5.0, "deduction": 0, "net_weight": 5.0}
    data = {
        "challan_details": {"to_customer": "P", "from_company": {"name": "AEL", "address": "Pune"}},
        "items": [{"job_no": "N-1", "po_no": "13529/13530/13545/13547/13548", "party_job_no": "4654-0000-00-05",
                   "line_items": [line], "summary": {"material": "CRNO", "sets": 1, "total_weight": 5,
                                                     "total_deduction": 0, "net_total_weight": 5}}],
        "grand_total_weight": 5, "receipts": pd.DataFrame(), "qc_signoffs": [],
    }
    mock_pdf = _pdf_mock()
    mock_pdf.output.return_value = b"%PDF"
    with patch('src.pdf_generator.service.pdf_service.FPDF', return_value=mock_pdf):
        pdf_service.generate_delivery_challan_pdf(data)
    texts = _texts(mock_pdf)
    assert "PO / Drg No" in texts
    po_cells = [t for t in texts if t.startswith("135") or t.startswith("Drg")]
    assert "".join(po_cells[:-1]) == "13529/13530/13545/13547/13548"
    assert po_cells[-1].startswith("Drg: ")
    assert len(po_cells) > 1  # wrapped onto extra rows instead of overflowing the column


@pytest.mark.parametrize("receipt_po, receipt_drg, expected_po, expected_drg", [
    ("", None, ": 13554", ": DRG-JC"),          # blank on the receipt: the order's values (receipt 10786 / N-6536 in prod)
    ("N/A", None, ": 13554", ": DRG-JC"),       # receipts saved 'N/A' when the order had no PO key
    ("13500", "DRG-OLD", ": 13500", ": DRG-OLD"),  # the receipt's own values win, so a reprint matches the original
])
def test_weight_receipt_falls_back_to_order_po_and_drawing(pdf_service, receipt_po, receipt_drg, expected_po, expected_drg):
    pdf_service.sales_order_service.get_sales_orders_for_job_card.return_value = [
        {'job_card_number': 'N-9', 'rate_per_kg': 90, 'order_date': None, 'po_no': '13554', 'party_job_no': 'DRG-JC',
         'designs_json': json.dumps([{'width': 100, 'length': 200}])},
    ]
    pdf_service.weight_receipt_service.get_job_card_material_type_map.return_value = {}
    receipt = {'WeightReceiptNumber': 'WR-9', 'JobCardNumber': 'N-9', 'PONumber': receipt_po, 'Date': '23/12/2026',
               'DesignDetailsWithWeightsJSON': json.dumps([{'width': 100, 'length': 200, 'actual_weight': 5,
                                                            'party_job_no': receipt_drg}])}
    mock_pdf = _pdf_mock()
    with patch('src.pdf_generator.service.pdf_service.FPDF', return_value=mock_pdf):
        pdf_service.generate_weight_receipt_pdf([receipt])
    texts = _texts(mock_pdf)
    assert expected_po in texts and expected_drg in texts
