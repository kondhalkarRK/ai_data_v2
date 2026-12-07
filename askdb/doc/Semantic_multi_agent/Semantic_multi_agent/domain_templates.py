"""Predefined enterprise domain templates for semantic layer generation."""

DOMAIN_TEMPLATES = {
    "Automobile": {
        "subtitle": "OEM Manufacturing, Dealership Sales, Connected Telematics & Warranty",
        "business_context": (
            "Enterprise automotive data ecosystem spanning vehicle assembly, VIN-level configuration, "
            "dealership retail sales, connected vehicle telemetry, service repair orders, parts inventory, "
            "and OEM warranty claims adjudication."
        ),
        "business_values": [
            "Warranty Cost Reduction",
            "First-Time Fix Rate",
            "Fleet Uptime & Telematics Safety",
            "Dealer Inventory Turn Velocity",
            "Customer Lifetime Service Retention",
        ],
        "keywords": [
            "VIN", "MSRP", "Powertrain", "Trim Level", "Dealer Code", "Warranty Claim",
            "DTC Fault Code", "Service Bay", "OEM Part SKU", "Odometer Reading", "Recall Campaign", "Days on Lot"
        ],
        "canonical_kpis": [
            "Warranty Claims per 1,000 Vehicles",
            "Average Repair Turnaround Hours",
            "Gross Margin per Retail Unit",
            "Connected Fleet Alert Rate",
        ],
    },
    "Insurance": {
        "subtitle": "Policy Administration, Underwriting, Claims Settlement & Reinsurance",
        "business_context": (
            "Multi-line P&C and Life insurance analytics landscape covering policyholder demographics, "
            "policy endorsements, earned/written premiums, FNOL claims intake, adjuster investigations, "
            "subrogation recoveries, and reinsurance treaties."
        ),
        "business_values": [
            "Combined Ratio Optimization",
            "Claims Cycle Time Acceleration",
            "Underwriting Risk Precision",
            "Fraud & Leakage Prevention",
            "Policy Retention & Cross-Sell",
        ],
        "keywords": [
            "Policy Number", "Written Premium", "Earned Premium", "Incurred Loss", "Loss Ratio",
            "FNOL", "Deductible", "Coverage Limit", "Underwriter", "Adjuster", "Subrogation", "Reinsurance Treaty"
        ],
        "canonical_kpis": [
            "Net Loss Ratio (%)",
            "Average Claim Severity",
            "Claim Frequency per 100 Policies",
            "Policy Renewal Retention Rate",
        ],
    },
    "Healthcare": {
        "subtitle": "EHR Encounters, Clinical Coding, Payer Claims & Care Quality",
        "business_context": (
            "Integrated hospital and payer clinical data platform unifying patient demographics, "
            "inpatient/outpatient encounters, attending providers, ICD-10 diagnoses, CPT procedures, "
            "lab observations, and payer claim reimbursements."
        ),
        "business_values": [
            "30-Day Readmission Reduction",
            "Length of Stay Efficiency",
            "Clean Claim First-Pass Rate",
            "Clinical Care Gap Closure",
            "Patient Safety & Outcomes",
        ],
        "keywords": [
            "Patient MRN", "Encounter ID", "NPI Provider", "ICD-10 Diagnosis", "CPT Procedure",
            "DRG Code", "Length of Stay (LOS)", "Readmission Flag", "Payer Plan", "Allowed Amount", "Denial Reason"
        ],
        "canonical_kpis": [
            "30-Day All-Cause Readmission Rate",
            "Average Length of Stay (Days)",
            "Net Collection Rate (%)",
            "ED Wait Time Minutes",
        ],
    },
}
