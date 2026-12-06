"""
Central configuration for the Product & Inventory Synchronization System.

Everything that a business user may want to tune (thresholds, column aliases,
domain vocabulary, stock policy) lives here so that the core logic never
hardcodes product names or file-specific details.
"""
from __future__ import annotations

from dataclasses import dataclass, field, asdict
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent
OUTPUT_DIR = BASE_DIR / "output"
LEDGER_PATH = OUTPUT_DIR / "processing_ledger.json"
REVIEW_LOG_PATH = OUTPUT_DIR / "manual_review_log.jsonl"
LOG_PATH = OUTPUT_DIR / "sync.log"
OUTPUT_FILENAME = "Updated_Product_Catalogue.xlsx"

APP_NAME = "SyncIQ"
APP_TAGLINE = "AI-Powered Product & Inventory Synchronization"

# --------------------------------------------------------------------------- #
# Column schema                                                               #
# --------------------------------------------------------------------------- #
# Canonical field -> accepted header variants (compared after normalisation:
# lower-case, non-alphanumerics removed). This lets the app accept files whose
# headers are spelled slightly differently ("Delivered Qty", "Sale Price (Rs)").
CATALOGUE_COLUMNS: dict[str, list[str]] = {
    "product_id": ["product_id", "product id", "productid", "id"],
    "parent_product_name": ["parent_product_name", "parent product name", "product name", "parent name"],
    "child_product_name": ["child_product_name", "child product name", "variant name", "child name"],
    "item_code": ["item_code", "item code", "sku", "itemcode"],
    "price": ["price", "sale price", "selling price"],
    "mrp_price": ["mrp_price", "mrp price", "mrp"],
    "stock": ["stock", "stock qty", "inventory", "stock quantity"],
    "quantity": ["quantity", "pack quantity", "variant quantity"],
    "unit": ["unit", "uom", "unit of measure"],
    "type": ["type", "product type"],
    "Category": ["category"],
    "Sub-category": ["sub-category", "subcategory", "sub category"],
    "Brand": ["brand"],
    "Status": ["status"],
}
CATALOGUE_REQUIRED = ["parent_product_name", "price", "mrp_price", "stock"]
CATALOGUE_RECOMMENDED = ["product_id", "child_product_name", "quantity", "unit", "Category", "Sub-category"]

FARMER_COLUMNS: dict[str, list[str]] = {
    "product_name": ["product name", "product", "item name", "name"],
    "category": ["product category", "category"],
    "ordered_qty": ["ordered quantity", "ordered qty", "order qty", "ordered qnty"],
    "delivered_qty": ["delivered qnty", "delivered quantity", "delivered qty", "delivered"],
    "unit": ["unit", "uom"],
    "cost_price": ["cost price", "cp"],
    "pack_size": ["pack size", "packsize"],
    "pack_count": ["count of pack", "pack count", "no of packs", "number of packs"],
    "sale_price": ["sale price", "selling price", "sp"],
    "mrp": ["mrp", "mrp price", "maximum retail price"],
}
FARMER_REQUIRED = ["product_name", "delivered_qty", "sale_price", "mrp"]
FARMER_RECOMMENDED = ["category", "unit", "pack_size", "pack_count"]

# --------------------------------------------------------------------------- #
# Domain vocabulary (configurable, NOT tied to a specific input file)         #
# --------------------------------------------------------------------------- #
# Marketing / descriptive words that do not identify a product.
DESCRIPTOR_STOPWORDS = {
    "natural", "naturally", "organic", "fresh", "premium", "pure", "desi", "traditional",
    "homemade", "home", "made", "grown", "ripen", "ripened", "quality", "best", "new",
    "the", "and", "with", "of", "for", "from", "a", "an", "by", "in", "on", "to",
    "day", "after", "delivery", "weekly", "pre", "order", "discounted", "special",
    "approx", "approximately", "pc", "pcs", "piece", "pieces", "pack", "packet",
}

# Words that qualify a product but cannot, on their own, identify it
# (sharing only "green" must never be enough to match "Lettuce Green" to "Chana Green Leaf").
MODIFIER_TOKENS = {
    "red", "green", "yellow", "black", "white", "brown", "golden", "purple", "orange",
    "small", "medium", "large", "big", "mini", "baby", "long", "round", "local",
}
# Colour words: when both names carry colours and they disagree it is a different variant.
COLOR_TOKENS = {"red", "green", "yellow", "black", "white", "brown", "golden", "purple", "orange"}

# Regional / alternate names -> canonical English token. Extend freely.
SYNONYMS: dict[str, str] = {
    "palak": "spinach", "pudina": "mint", "dhania": "coriander", "kothamalli": "coriander",
    "gobi": "cauliflower", "gobhi": "cauliflower", "phoolgobi": "cauliflower",
    "bandgobhi": "cabbage", "aloo": "potato", "alu": "potato",
    "pyaz": "onion", "pyaaz": "onion", "kanda": "onion", "tamatar": "tomato",
    "bhindi": "okra", "ladyfinger": "okra", "baingan": "brinjal", "eggplant": "brinjal",
    "aubergine": "brinjal", "lauki": "bottlegourd", "ghiya": "bottlegourd",
    "karela": "bittergourd", "tori": "ridgegourd", "turai": "ridgegourd", "jhingi": "ridgegourd",
    "kela": "banana", "plantain": "banana", "chukandar": "beetroot", "beet": "beetroot",
    "shimla": "capsicum", "bellpepper": "capsicum", "mirch": "chilli", "chili": "chilli",
    "adrak": "ginger", "lehsun": "garlic", "lahsun": "garlic", "nimbu": "lemon",
    "kheera": "cucumber", "gajar": "carrot", "mooli": "radish", "methi": "fenugreek",
    "sarson": "mustard", "amrood": "guava", "papita": "papaya", "chiku": "sapota",
    "chikoo": "sapota", "aam": "mango",
    "drumsticks": "drumstick", "moringa": "drumstick", "arugula": "rocket",
}
# Multi-word phrases collapsed before tokenising (so "bottle gourd" == "lauki").
PHRASE_SYNONYMS: dict[str, str] = {
    "bottle gourd": "bottlegourd", "bitter gourd": "bittergourd", "ridge gourd": "ridgegourd",
    "lady finger": "okra", "bell pepper": "capsicum", "shimla mirch": "capsicum",
    "phool gobi": "cauliflower", "phool gobhi": "cauliflower", "band gobhi": "cabbage",
    "rose apple": "roseapple",
}
ABBREVIATIONS: dict[str, str] = {
    "veg": "vegetable", "vegs": "vegetable", "kgs": "kg", "gms": "gm", "grams": "gm",
    "gram": "gm", "g": "gm", "ltrs": "ltr", "litre": "ltr", "liter": "ltr", "l": "ltr",
    "nos": "piece", "pc": "piece", "pcs": "piece", "bunch": "bundle",
}

# --------------------------------------------------------------------------- #
# Units                                                                       #
# --------------------------------------------------------------------------- #
# unit -> (dimension, factor to base unit). Base units: gm, ml, count.
UNIT_TABLE: dict[str, tuple[str, float]] = {
    "gm": ("weight", 1.0), "g": ("weight", 1.0), "gram": ("weight", 1.0), "grams": ("weight", 1.0),
    "gms": ("weight", 1.0), "kg": ("weight", 1000.0), "kgs": ("weight", 1000.0),
    "ml": ("volume", 1.0), "ltr": ("volume", 1000.0), "l": ("volume", 1000.0),
    "litre": ("volume", 1000.0), "liter": ("volume", 1000.0),
    "piece": ("count", 1.0), "pc": ("count", 1.0), "pcs": ("count", 1.0), "nos": ("count", 1.0),
    "bundle": ("bundle", 1.0), "bunch": ("bundle", 1.0),
    "punnet": ("punnet", 1.0), "dozen": ("count", 12.0), "box": ("box", 1.0),
}

# Category families: two category labels are "compatible" when they fall in the same
# family, even if the two files use different taxonomies ("Vegetables" vs "Veggies & Fruits").
CATEGORY_GROUPS: dict[str, list[str]] = {
    "fresh_produce": ["vegetable", "veggie", "fruit", "leafy", "salad", "green", "herb",
                      "exotic", "produce", "mango", "sprout", "microgreen"],
    "dairy": ["dairy", "milk", "paneer", "ghee", "curd", "butter", "cheese", "a2"],
    "grocery": ["grocery", "groceries", "flour", "millet", "spice", "masala", "rice", "dal",
                "pulse", "oil", "dry", "seed", "nut", "sugar", "jaggery"],
    "prepared": ["ready", "eat", "cook", "snack", "sweet", "drink", "beverage", "juice",
                 "pickle", "candy", "festival"],
    "personal_care": ["personal", "care", "soap", "hair", "skin"],
}

# Catalogue categories that indicate a retired / hidden product (soft penalty only).
INACTIVE_CATEGORIES = {"not used", "inactive", "discontinued", "archived"}


@dataclass
class MatchingConfig:
    """Tunable matching & processing parameters (exposed in the dashboard sidebar)."""

    auto_match_threshold: float = 95.0      # >= : exact / high-confidence automatic match
    strong_match_threshold: float = 85.0    # >= : auto only if context fully validated
    review_threshold: float = 70.0          # >= : manual review; below: unmatched
    ambiguity_margin: float = 5.0           # runner-up within this many points -> review
    size_tolerance: float = 0.05            # 5% tolerance when comparing pack sizes
    token_match_cutoff: float = 85.0        # per-token fuzzy cutoff for core-token coverage
    use_semantic: bool = True               # enable Layer 4
    semantic_backend: str = "auto"          # "auto" | "sentence-transformers" | "tfidf"
    semantic_model: str = "all-MiniLM-L6-v2"
    semantic_only_cap: float = 80.0         # semantic-only evidence can never auto-apply
    category_mismatch_penalty: float = 12.0
    inactive_category_penalty: float = 5.0
    color_conflict_penalty: float = 30.0
    max_candidates: int = 5
    # Stock policy. The business rule is: New Stock = Existing Stock + Delivered Qnty.
    # "count_of_pack" is offered for catalogues whose stock is counted in packs.
    stock_increment_source: str = "delivered_qty"   # "delivered_qty" | "count_of_pack"
    allow_reprocessing: bool = False

    def to_dict(self) -> dict:
        return asdict(self)


DEFAULT_CONFIG = MatchingConfig()
