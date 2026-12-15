from typing import List
import requests
import msal
from src.shared.utils.logger_config import setup_logger
from src.shared.integrations.google_drive_service import google_drive_service, TransientAPIError
from src.data_entry.models.sales_order_models import SalesOrderRequest, SalesOrderDropdownData, PowerAutomatePlannerRequest, FullCoilSaleRequest, DesignDetail
from src.data_entry.service.rm_used_service import RMUsedService
from src.data_entry.models.rm_used_models import RMUsedRequest
from config import settings

from datetime import date, datetime

import json
import pandas as pd

logger = setup_logger(__name__)

class SalesOrderService:
    MATERIAL_TYPE_PREFIX_MAP = {
        "CR COIL": "RM-",
        "CRGO EI": "RG-",
        "CRNO EI": "RN-",
        "CRNO EI TRD": "RN-",
        "CRNO TL": "N-",
        "CRGO TL": "G-",
    }
    DEFAULT_PREFIX = "RM-" # Fallback as per user's request

    def _get_prefix_from_material_type(self, material_type: str) -> str:
        """Helper to get the job card prefix based on material type."""
        normalized_type = material_type.strip().upper()
        return self.MATERIAL_TYPE_PREFIX_MAP.get(normalized_type, self.DEFAULT_PREFIX)

    def __init__(self, pa_client_id: str, pa_client_secret: str, pa_tenant_id: str):
        self.google_service = google_drive_service
        self.spreadsheet_id = settings.api.google_sheets_id
        self.rm_used_service = RMUsedService()
        self.pa_client_id = pa_client_id
        self.pa_client_secret = pa_client_secret
        self.pa_tenant_id = pa_tenant_id

    @staticmethod
    def _max_job_card_number(values: pd.Series, prefix: str):
        """Highest numeric suffix among job card numbers with this prefix, or None."""
        values = values.astype(str).str.strip()
        matching = values[values.str.startswith(prefix, na=False)]
        if matching.empty:
            return None
        numbers = pd.to_numeric(matching.str.split('-').str.get(1), errors='coerce').dropna()
        return None if numbers.empty else int(numbers.max())

    def generate_sequential_job_card_number(self, material_type: str) -> str:
        """Generates the next sequential Job Card number based on the material type prefix.

        Looks at both 'Sales Order' and 'Sales Order-JC'. A save writes the
        two sheets one after the other, so a number can exist in only one of
        them if a save fails halfway; reading both keeps that number from
        being handed out a second time.
        """
        prefix = self._get_prefix_from_material_type(material_type)
        # Define a default starting number if no previous numbers are found.
        start_number = 1

        try:
            found = []
            for sheet, column in (("Sales Order", "Job Card"), ("Sales Order-JC", "job_card_number")):
                df = self.google_service.get_worksheet_data(self.spreadsheet_id, sheet, header_row=1)
                if not df.empty and column in df.columns:
                    n = self._max_job_card_number(df[column], prefix)
                    if n is not None:
                        found.append(n)

            if not found:
                return f"{prefix}{start_number}"
            return f"{prefix}{max(found) + 1}"
        except Exception as e:
            logger.error(f"Error generating job card number: {str(e)}")
            # Fallback to a timestamp-based format to ensure uniqueness and avoid errors.
            return f"{prefix}{datetime.now().strftime('%y%m%d%H%M%S')}"

    def get_dropdown_data(self) -> SalesOrderDropdownData:
        """Fetches dropdown data for the Sales Order form."""
        try:
            df = self.google_service.get_worksheet_data(self.spreadsheet_id, "Sales Order", header_row=1)
            if df.empty:
                return SalesOrderDropdownData()

            all_party_names = []
            try:
                # Based on debugging, the real headers start at row 2 for this sheet
                customer_df = self.google_service.get_worksheet_data(self.spreadsheet_id, "Customer Collection Report", header_row=2)
                if not customer_df.empty and "Customer Names" in customer_df.columns:
                    all_party_names = sorted(customer_df["Customer Names"].dropna().unique().tolist())
                    
                # Fallback to Sales Order sheet if missing
                if not all_party_names and "Party Name" in df.columns:
                    logger.info("Falling back to 'Party Name' from Sales Order sheet")
                    all_party_names = sorted(df["Party Name"].dropna().unique().tolist())
            except Exception as e:
                logger.error(f"Error fetching from Customer Collection Report: {e}")
                if "Party Name" in df.columns:
                    all_party_names = sorted(df["Party Name"].dropna().unique().tolist())
            
            active_party_names = []
            if "Party Name" in df.columns:
                active_party_names = sorted(df["Party Name"].dropna().unique().tolist())
            
            hole_sizes = []
            if "Hole Size" in df.columns:
                # Ensure values are integers
                hole_sizes = sorted([int(s) for s in df["Hole Size"].dropna().unique() if str(s).isdigit()])

            coatings = []
            if "Coating" in df.columns:
                coatings = sorted(df["Coating"].dropna().unique().tolist())

            return SalesOrderDropdownData(
                party_names=all_party_names,
                all_party_names=all_party_names,
                active_party_names=active_party_names,
                hole_sizes=hole_sizes,
                coatings=coatings
            )
        except Exception as e:
            logger.error(f"Error getting dropdown data for Sales Order: {str(e)}")
            return SalesOrderDropdownData()

    def save_sales_order(self, request: SalesOrderRequest) -> bool:
        """Saves a new sales order entry, determines child flow status, and saves to sheets."""
        try:
            # Determine if the order is for a "Ready" item
            is_ready_order = False
            if request.designs and request.designs[0].hole == "Ready Entry":
                is_ready_order = True

            if is_ready_order:
                # For Ready orders, the card number is already generated on the frontend
                # and stored in the party_job_no of the first design.
                request.job_card_number = request.designs[0].party_job_no
            else:
                # For standard orders, if no job card is provided, generate one.
                # Otherwise, trust the one from the request (generated by the frontend).
                request.job_card_number = self.generate_sequential_job_card_number(request.designs[0].type)

            # Determine run_child_flow status before saving
            request.run_child_flow = False
            if request.po_no:
                try:
                    df = self.google_service.get_worksheet_data(self.spreadsheet_id, "Sales Order-JC", header_row=1)
                    if df.empty or 'po_no' not in df.columns or 'party_name' not in df.columns:
                        request.run_child_flow = True
                    else:
                        df['po_no'] = df['po_no'].astype(str).str.strip().str.lower()
                        df['party_name'] = df['party_name'].astype(str).str.strip().str.lower()
                        processed_po_no = request.po_no.strip().lower()
                        processed_party_name = request.party_name.strip().lower()
                        matching_orders = df[
                            (df['po_no'] == processed_po_no) &
                            (df['party_name'] == processed_party_name)
                        ]
                        if matching_orders.empty:
                            request.run_child_flow = True
                except Exception as e:
                    logger.error(f"Could not determine runChildFlow status due to error: {e}. Defaulting to False.")
                    request.run_child_flow = False

            # Determine order type before saving
            if not request.order_type:
                request.order_type = request.determine_order_type()

            worksheet_name_jc = "Sales Order-JC"
            headers_jc = [
                "order_date", "po_no", "party_name", "delivery_date", "job_card_number",
                "hole_size", "number_of_cores", "rate_per_kg", "header_core_stack", "coating", "designs_json",
                "status", "order_type"
            ]
            self.google_service.ensure_worksheet_with_headers(self.spreadsheet_id, worksheet_name_jc, headers_jc)

            designs_json = json.dumps([d.model_dump() for d in request.designs])
            
            status = "Coils Assigned" if request.assigned_coils else "Pending Coil Assignment"

            data_row_jc = [
                request.order_date.strftime("%d/%m/%Y"), request.po_no, request.party_name,
                request.delivery_date.strftime("%d/%m/%Y"), request.job_card_number,
                request.hole_size, request.number_of_cores, request.rate_per_kg,
                request.header_core_stack, request.coating, designs_json, status, request.order_type
            ]

            success_jc = self.google_service.append_data(self.spreadsheet_id, worksheet_name_jc, [data_row_jc])
            if not success_jc:
                logger.error(f"Failed to save new Sales Order to {worksheet_name_jc}.")
                return False

            # Save design details to the main 'Sales Order' sheet
            sales_order_rows = []
            for design in request.designs:
                sales_order_rows.append([
                    request.job_card_number, request.order_date.strftime("%d/%m/%Y"), request.po_no,
                    design.party_job_no, request.party_name, design.width, design.length, design.mm_stack,
                    design.pcs, request.hole_size, design.hole, design.sets, design.weight, design.type,
                    design.thk, request.rate_per_kg, request.delivery_date.strftime("%d/%m/%Y"), design.fm_name
                ])
            
            logger.info(f"Attempting to save {len(sales_order_rows)} rows to 'Sales Order' sheet.")
            success_so = self.google_service.insert_row_before_last(self.spreadsheet_id, "Sales Order", sales_order_rows)

            if not success_so:
                logger.error(f"Failed to save design details for SO {request.job_card_number}.")
                if self._sales_order_rows_exist(request.job_card_number):
                    # The insert landed and only its response was lost.
                    logger.warning(f"Design rows for {request.job_card_number} are present in 'Sales Order' despite the error; continuing.")
                else:
                    self._roll_back_job_card_row(request.job_card_number)
                    return False

            # Conditionally create Raw Material Used entries
            if request.assigned_coils:
                for assigned_coil in request.assigned_coils:
                    rm_used_request = RMUsedRequest(
                        rm_used_date=datetime.now().date(),
                        card_no=request.job_card_number,
                        coil_no=assigned_coil.coil_no,
                        weight=assigned_coil.weight_used,
                        machine='',
                        remarks='Slitting'
                    )
                    self.rm_used_service.create_rm_used(rm_used_request)

            logger.info(f"Successfully saved Sales Order {request.job_card_number} and all related entries.")
            return True
        except Exception as e:
            logger.error(f"Error saving sales order: {str(e)}")
            return False

    def _sales_order_rows_exist(self, job_card_number: str) -> bool:
        """True if 'Sales Order' already has rows for this job card. False if not, or if it can't be read."""
        try:
            worksheet = self.google_service.client.open_by_key(self.spreadsheet_id).worksheet("Sales Order")
            return bool(worksheet.findall(job_card_number, in_column=1))
        except Exception as e:
            logger.error(f"Could not check 'Sales Order' for {job_card_number}: {e}")
            return False

    def _roll_back_job_card_row(self, job_card_number: str) -> None:
        """Removes the 'Sales Order-JC' row of a save whose design rows were not written.

        Without this the order is half saved: it shows in 'Sales Order-JC'
        (and in the pending lists built from it) but not in 'Sales Order'.
        """
        try:
            removed = self.google_service.delete_rows_by_key(
                self.spreadsheet_id, "Sales Order-JC",
                key_value=job_card_number, key_column_index=4,
            )
        except Exception as e:
            removed = False
            logger.error(f"Rollback of {job_card_number} in 'Sales Order-JC' raised: {e}")
        if removed:
            logger.info(f"Rolled back {job_card_number} from 'Sales Order-JC' after the 'Sales Order' write failed.")
        else:
            logger.error(
                f"{job_card_number} is in 'Sales Order-JC' but not in 'Sales Order'. "
                f"Open it in Update Sales Order and save to write its design rows."
            )

    def save_full_coil_sale(self, request: FullCoilSaleRequest) -> bool:
        """Saves a new Full Coil Sale entry to the 'Sales Order' sheet."""
        try:
            row = [""] * 24
            row[0] = request.job_card
            row[1] = request.order_date.strftime("%d/%m/%Y")
            row[2] = request.po_no
            row[3] = ""  # Party Job No
            row[4] = request.party_name
            row[5] = request.width
            row[6] = ""  # Length
            row[7] = ""  # MM
            row[8] = ""  # Stack
            row[9] = ""  # Hole Size
            row[10] = ""  # No Of Holes
            row[11] = 0  # No Of Set
            row[12] = request.qty
            row[13] = request.material_type
            row[14] = request.thk
            row[15] = request.rate
            row[16] = request.delivery_date.strftime("%d/%m/%Y")
            row[17] = request.remark
            row[18] = request.order_date.month
            row[19] = ""  # Despatch Qty
            row[20] = request.order_date.year  # Logged Year
            row[21] = ""  # Shortclose/cancel
            row[22] = request.grade
            row[23] = request.coating

            success = self.google_service.insert_row_before_last(self.spreadsheet_id, "Sales Order", [row])
            if success:
                logger.info(f"Successfully saved Full Coil Sale {request.job_card}.")
                return True
            else:
                logger.error(f"Failed to save Full Coil Sale {request.job_card}.")
                return False
        except Exception as e:
            logger.error(f"Error saving Full Coil Sale: {str(e)}")
            return False
            
    def invoke_power_automate_flow(self, request: SalesOrderRequest):
        """Invokes the Power Automate flow to create a new task in Planner."""
        try:
            power_automate_url = "https://default86082795378140f4a43d78edf0f958.cf.environment.api.powerplatform.com:443/powerautomate/automations/direct/workflows/ab661c7ddcdf4d889726125b8c0e52d9/triggers/manual/paths/invoke?api-version=1"
            
            planner_request = PowerAutomatePlannerRequest(
                companyName=request.party_name,
                jobNumber=request.job_card_number,
                poNumber=request.po_no,
                jobDate=request.order_date.strftime("%Y-%m-%d"),
                orderType="MFG",
                runChildFlow=request.run_child_flow or False
            )
            data = planner_request.model_dump()

            authority = f"https://login.microsoftonline.com/{self.pa_tenant_id}"
            scope = ["https://service.flow.microsoft.com//.default"]

            app = msal.ConfidentialClientApplication(
                client_id=self.pa_client_id,
                client_credential=self.pa_client_secret,
                authority=authority
            )

            result = app.acquire_token_for_client(scopes=scope)

            if "access_token" in result:
                headers = {
                    'Authorization': f'Bearer {result["access_token"]}',
                    'Content-Type': 'application/json'
                }
                response = requests.post(power_automate_url, headers=headers, json=data)
                response.raise_for_status()  # Raise an exception for bad status codes
                logger.info(f"Successfully invoked Power Automate flow for job card {request.job_card_number}.")
            else:
                logger.error(f"Failed to acquire access token for Power Automate flow. Error: {result.get('error_description')}")

        except requests.exceptions.RequestException as e:
            logger.error(f"Error invoking Power Automate flow: {str(e)}")
        except Exception as e:
            logger.error(f"An unexpected error occurred during Power Automate invocation: {str(e)}")

    def get_sales_orders_for_job_card(self, start_date=None, end_date=None, include_designs: bool = False) -> List[dict]:
        """Fetches sales orders from the 'Sales Order-JC' sheet, optionally filtered by date."""
        try:
            df = self.google_service.get_worksheet_data(self.spreadsheet_id, "Sales Order-JC", header_row=1)
            if df.empty:
                return []

            # Convert order_date to datetime for filtering
            df['order_date'] = pd.to_datetime(df['order_date'], errors='coerce', dayfirst=True)

            # Filter by date range if provided
            if start_date:
                df = df[df['order_date'].dt.date >= start_date]
            if end_date:
                df = df[df['order_date'].dt.date <= end_date]
            
            if not include_designs:
                if 'designs_json' in df.columns:
                    df = df.drop(columns=['designs_json'])

            return df.to_dict('records')
        except Exception as e:
            logger.error(f"Error fetching sales orders for job card: {str(e)}")
            return []

    def get_pending_sales_orders(self) -> List[dict]:
        """Fetches sales orders with 'Pending Coil Assignment' status."""
        try:
            df = self.google_service.get_worksheet_data(self.spreadsheet_id, "Sales Order-JC", header_row=1)
            if df.empty or 'status' not in df.columns:
                return []

            pending_df = df[df['status'] == 'Pending Coil Assignment']
            return pending_df.to_dict('records')
        except Exception as e:
            logger.error(f"Error fetching pending sales orders: {str(e)}")
            return []

    def assign_coils_to_sales_order(self, job_card_number: str, assigned_coils: List) -> bool:
        """Assigns coils to an existing sales order and updates its status."""
        try:
            # 1. Update the status in the 'Sales Order-JC' sheet
            worksheet = self.google_service.client.open_by_key(self.spreadsheet_id).worksheet("Sales Order-JC")
            cell = worksheet.find(job_card_number, in_column=5) # job_card_number is in the 5th column
            if not cell:
                logger.error(f"Sales Order with Job Card No. {job_card_number} not found.")
                return False
            
            # Assuming 'status' is the 11th column
            worksheet.update_cell(cell.row, 11, "Coils Assigned")

            # 2. Create Raw Material Used entries
            today = datetime.now().date()
            for coil in assigned_coils:
                rm_used_request = RMUsedRequest(
                    rm_used_date=today,
                    card_no=job_card_number,
                    coil_no=coil.coil_no,
                    weight=coil.weight_used,
                    machine='',
                    remarks='Slitting'
                )
                self.rm_used_service.create_rm_used(rm_used_request)

            logger.info(f"Coils assigned and status updated for Sales Order {job_card_number}.")
            return True
        except Exception as e:
            logger.error(f"Error assigning coils to sales order {job_card_number}: {str(e)}")
            return False

    def get_job_cards_for_party_and_date_range(self, party_name: str, start_date: date, end_date: date) -> List[dict]:
        """Fetches job cards for a specific party within a date range."""
        try:
            df = self.google_service.get_worksheet_data(self.spreadsheet_id, "Sales Order-JC", header_row=1)
            if df.empty:
                return []

            df['order_date'] = pd.to_datetime(df['order_date'], errors='coerce', dayfirst=True).dt.date
            
            df['party_name'] = df['party_name'].astype(str).str.strip().str.lower()
            processed_party_name = party_name.strip().lower()
            filtered_df = df[
                (df['party_name'] == processed_party_name) &
                (df['order_date'] >= start_date) &
                (df['order_date'] <= end_date)
            ]
            return filtered_df.to_dict('records')
        except Exception as e:
            logger.error(f"Error fetching job cards for party {party_name}: {str(e)}")
            return []

    def get_all_assigned_coils_df(self) -> pd.DataFrame:
        """
        Fetches the entire 'Raw Material Used' sheet to get all assigned coils.
        This is a delegation to the RMUsedService for architectural clarity.
        """
        return self.rm_used_service.get_all_used_coils_df()

    def get_sales_orders_by_party(self, party_name: str) -> List[dict]:
        """Fetches all job cards from 'Sales Order-JC' for a given party name, with designs included."""
        try:
            df = self.google_service.get_worksheet_data(self.spreadsheet_id, "Sales Order-JC", header_row=1)
            if df.empty or 'party_name' not in df.columns:
                return []

            df['party_name_lower'] = df['party_name'].astype(str).str.strip().str.lower()
            processed_party_name = party_name.strip().lower()

            filtered_df = df[df['party_name_lower'] == processed_party_name].copy()
            filtered_df = filtered_df.drop(columns=['party_name_lower'])

            return filtered_df.to_dict('records')
        except TransientAPIError:
            raise
        except Exception as e:
            logger.error(f"Error fetching sales orders for party {party_name}: {str(e)}")
            return []

    def update_sales_order_designs(self, job_card_number: str, updated_designs: List[DesignDetail], jc_data: dict) -> bool:
        """Updates the designs for an existing sales order in both sheets.

        Steps:
        1. Update the designs_json cell in 'Sales Order-JC'
        2. Delete all existing rows for this job card in the flat 'Sales Order' sheet
        3. Re-insert the updated design rows into the flat 'Sales Order' sheet
        """
        try:
            # Step 1: Update designs_json in Sales Order-JC
            # The 'job_card_number' is in column index 4 (5th column) in the JC sheet
            # The 'designs_json' is in column index 10 (11th column) in the JC sheet
            new_designs_json = json.dumps([d.model_dump() for d in updated_designs])
            success_jc = self.google_service.update_cell_by_key(
                self.spreadsheet_id, "Sales Order-JC",
                key_value=job_card_number,
                key_column_index=4,  # job_card_number column
                target_column_index=10,  # designs_json column
                new_value=new_designs_json
            )
            if not success_jc:
                logger.error(f"Failed to update designs_json in Sales Order-JC for {job_card_number}.")
                return False

            # Step 2: Delete old rows from flat 'Sales Order' sheet
            # 'Job Card' is the first column (index 0) in the Sales Order sheet
            delete_success = self.google_service.delete_rows_by_key(
                self.spreadsheet_id, "Sales Order",
                key_value=job_card_number,
                key_column_index=0
            )
            if not delete_success:
                logger.error(f"Failed to delete old design rows for {job_card_number} from 'Sales Order' sheet.")
                return False

            # Step 3: Re-insert updated rows into flat 'Sales Order' sheet
            # Reconstruct header data from jc_data for the flat sheet row format
            order_date_str = str(jc_data.get('order_date', ''))
            po_no = str(jc_data.get('po_no', ''))
            party_name = str(jc_data.get('party_name', ''))
            delivery_date_str = str(jc_data.get('delivery_date', ''))
            hole_size = jc_data.get('hole_size', '')
            rate_per_kg = jc_data.get('rate_per_kg', '')

            sales_order_rows = []
            for design in updated_designs:
                sales_order_rows.append([
                    job_card_number, order_date_str, po_no,
                    design.party_job_no, party_name, design.width, design.length, design.mm_stack,
                    design.pcs, hole_size, design.hole, design.sets, design.weight, design.type,
                    design.thk, rate_per_kg, delivery_date_str, design.fm_name
                ])

            logger.info(f"Re-inserting {len(sales_order_rows)} updated rows for {job_card_number} into 'Sales Order' sheet.")
            success_so = self.google_service.insert_row_before_last(self.spreadsheet_id, "Sales Order", sales_order_rows)

            if not success_so:
                logger.error(f"Failed to re-insert updated design rows for {job_card_number}.")
                return False

            logger.info(f"Successfully updated Sales Order {job_card_number} designs in both sheets.")
            return True
        except TransientAPIError:
            raise
        except Exception as e:
            logger.error(f"Error updating sales order designs for {job_card_number}: {str(e)}")
            return False