from pydantic import BaseModel, Field, field_validator
from datetime import date
from typing import List, Dict, Optional, Literal
from src.quality.fg_qc import FGQCSignOff

def is_building_core_entry(weight_entry_type) -> bool:
    """True for a Building Core receipt, whether its weight came from the scale
    ("Building Core") or was typed in ("Building Core (Manual)")."""
    return 'Building Core' in str(weight_entry_type or '')


class WeighedDesignDetail(BaseModel):
    """Model for a single design detail with its actual weight."""
    party_job_no: Optional[str] = None
    width: float
    length: float
    mm_stack: Optional[float] = None
    thk: Optional[float] = None # Thickness (mm), carried over from the Sales Order design
    actual_weight: Optional[float] = None
    remark: Optional[str] = None
    design_deduction: Optional[float] = 0.0  # Per-design deduction
    sets: Optional[int] = None # Number of sets for this specific design (for Loose Strips/Itemized mode)

    @field_validator("thk", mode="before")
    @classmethod
    def coerce_thk(cls, v):
        # Thickness is display-only on the receipt; a blank or malformed value in
        # a legacy designs_json must never block saving a weight receipt.
        try:
            return float(v) if v not in (None, "") else None
        except (TypeError, ValueError):
            return None

class WeightReceiptRequest(BaseModel):
    """Request model for creating a new Weight Receipt."""
    weight_receipt_number: str
    receipt_date: date
    job_card_number: str
    party_name: str
    po_no: Optional[str] = None
    material: str
    sets: int
    designs: List[WeighedDesignDetail]
    weight_entry_type: str = "Loose Strips"
    total_weight: Optional[float] = None
    deduction: float = 0.0
    order_type: Optional[Literal["CORE_BUILDING", "LOOSE_STRIPS", "EI_READY"]] = None
    qc: Optional[FGQCSignOff] = None # QC sign-off for this dispatched lot, saved in the same sheet row

class WeightReceiptRecord(BaseModel):
    """Record model for Weight Receipt data."""
    weight_receipt_number: str
    receipt_date: date
    job_card_number: str
    party_name: str
    po_no: Optional[str] = None
    material: str
    sets: int
    designs_json: str
    weight_entry_type: str = "Loose Strips"
    total_weight: Optional[float] = None
    deduction: float = 0.0

    def to_list(self) -> list:
        """Convert to list format for Google Sheets."""
        return [
            self.weight_receipt_number,
            self.receipt_date.strftime("%d/%m/%Y"),
            self.job_card_number,
            self.party_name,
            self.po_no or "",
            self.material,
            self.sets,
            self.designs_json,
            self.weight_entry_type,
            self.total_weight,
            self.deduction,
        ]
