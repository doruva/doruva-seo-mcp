"""JSON-LD extraction and rich-result property checks.

The required/recommended lists follow Google Search Central's structured
data documentation as of 2025. They approximate Google's behaviour; the Rich
Results Test remains the authority.
"""

from __future__ import annotations

import json
import re
from collections.abc import Callable
from typing import Any
from urllib.parse import quote

from .htmlparse import extract_jsonld

DISCLAIMER = (
    "These checks approximate Google's documented required and recommended properties. "
    "They are not Google's validator; confirm eligibility with the Rich Results Test."
)

ARTICLE_TYPES = {
    "Article", "BlogPosting", "NewsArticle", "TechArticle", "ScholarlyArticle", "Report", "LiveBlogPosting",
    "AnalysisNewsArticle", "OpinionNewsArticle", "ReportageNewsArticle", "ReviewNewsArticle",
    "BackgroundNewsArticle", "AskPublicNewsArticle", "SatiricalArticle", "SocialMediaPosting",
    "DiscussionForumPosting",
}
PRODUCT_TYPES = {"Product", "IndividualProduct", "ProductModel", "SomeProducts", "Vehicle", "Car", "Motorcycle"}
ORG_TYPES = {
    "Organization", "Corporation", "NGO", "EducationalOrganization", "GovernmentOrganization",
    "NewsMediaOrganization", "OnlineBusiness", "OnlineStore", "SportsOrganization", "MedicalOrganization",
    "PerformingGroup", "ResearchOrganization", "Airline", "Consortium", "LibrarySystem", "WorkersUnion",
    "CollegeOrUniversity", "School",
}
LOCAL_TYPES = {
    "LocalBusiness", "Restaurant", "CafeOrCoffeeShop", "Bakery", "BarOrPub", "FastFoodRestaurant",
    "FoodEstablishment", "Store", "ClothingStore", "ElectronicsStore", "FurnitureStore", "GroceryStore",
    "HardwareStore", "BookStore", "JewelryStore", "ShoeStore", "SportingGoodsStore", "ToyStore", "PetStore",
    "Florist", "HomeGoodsStore", "Dentist", "MedicalClinic", "Physician", "Pharmacy", "Optician",
    "VeterinaryCare", "Hotel", "LodgingBusiness", "Motel", "BedAndBreakfast", "Hostel", "Resort", "AutoRepair",
    "AutoDealer", "AutomotiveBusiness", "GasStation", "BeautySalon", "HairSalon", "DaySpa", "NailSalon",
    "HealthAndBeautyBusiness", "HealthClub", "ExerciseGym", "SportsActivityLocation",
    "HomeAndConstructionBusiness", "Plumber", "Electrician", "HVACBusiness", "RoofingContractor",
    "GeneralContractor", "HousePainter", "Locksmith", "MovingCompany", "LegalService", "Attorney", "Notary",
    "RealEstateAgent", "ProfessionalService", "FinancialService", "AccountingService", "BankOrCreditUnion",
    "InsuranceAgency", "TravelAgency", "ChildCare", "DryCleaningOrLaundry", "EntertainmentBusiness",
    "NightClub", "EmploymentAgency", "Library", "ShoppingCenter", "TouristInformationCenter", "SelfStorage",
    "RecyclingCenter", "InternetCafe", "EmergencyService", "GovernmentOffice", "RadioStation",
    "TelevisionStation", "Hospital",
}
SOFTWARE_TYPES = {"SoftwareApplication", "MobileApplication", "WebApplication", "VideoGame"}
EVENT_TYPES = {
    "Event", "BusinessEvent", "ChildrensEvent", "ComedyEvent", "CourseInstance", "DanceEvent", "DeliveryEvent",
    "EducationEvent", "ExhibitionEvent", "Festival", "FoodEvent", "Hackathon", "LiteraryEvent", "MusicEvent",
    "PublicationEvent", "SaleEvent", "ScreeningEvent", "SocialEvent", "SportsEvent", "TheaterEvent",
    "VisualArtsEvent",
}
WEBPAGE_TYPES = {"WebPage", "ItemPage", "AboutPage", "ContactPage", "CollectionPage", "ProfilePage", "QAPage",
                 "SearchResultsPage", "CheckoutPage", "MedicalWebPage", "RealEstateListing"}

_ISO_DATE = re.compile(
    r"^\d{4}-\d{2}-\d{2}(?:[T ]\d{2}:\d{2}(?::\d{2}(?:\.\d+)?)?(?:Z|[+-]\d{2}:?\d{2})?)?$"
)
_ISO_DURATION = re.compile(
    r"^P(?=\d|T\d)(?:\d+Y)?(?:\d+M)?(?:\d+W)?(?:\d+D)?(?:T(?=\d)(?:\d+H)?(?:\d+M)?(?:\d+(?:\.\d+)?S)?)?$"
)


def rich_results_test_url(url: str | None) -> str:
    base = "https://search.google.com/test/rich-results"
    return f"{base}?url={quote(url, safe='')}" if url else base


def schema_validator_url(url: str | None) -> str:
    base = "https://validator.schema.org/"
    return f"{base}#url={quote(url, safe='')}" if url else base


def has_value(v: Any) -> bool:
    if v is None:
        return False
    if isinstance(v, str):
        return bool(v.strip())
    if isinstance(v, list):
        return any(has_value(x) for x in v)
    if isinstance(v, dict):
        return len(v) > 0
    return True


def as_list(v: Any) -> list[Any]:
    if v is None:
        return []
    return v if isinstance(v, list) else [v]


def type_names(node: Any) -> list[str]:
    if not isinstance(node, dict):
        return []
    out = []
    for t in as_list(node.get("@type")):
        if isinstance(t, str):
            out.append(re.sub(r"^(https?://schema\.org/|schema:)", "", t, flags=re.I))
    return out


def schema_nodes(data: Any) -> list[dict[str, Any]]:
    """Top-level entities, expanding @graph and WebPage.mainEntity."""
    nodes: list[dict[str, Any]] = []

    def visit(d: Any, depth: int = 0) -> None:
        if depth > 8:
            return
        if isinstance(d, list):
            for x in d:
                visit(x, depth + 1)
            return
        if not isinstance(d, dict):
            return
        if isinstance(d.get("@graph"), list):
            if d.get("@type"):
                nodes.append(d)
            visit(d["@graph"], depth + 1)
            return
        nodes.append(d)
        if set(type_names(d)) & WEBPAGE_TYPES:
            for child in as_list(d.get("mainEntity")):
                if isinstance(child, dict) and child.get("@type"):
                    visit(child, depth + 1)

    visit(data)
    return nodes


class Checker:
    def __init__(self, node: dict[str, Any]) -> None:
        self.node = node
        self.issues: list[dict[str, str]] = []

    def add(self, severity: str, prop: str, message: str) -> None:
        self.issues.append({"severity": severity, "property": prop, "message": message})

    def need(self, spec: str, severity: str = "error", node: dict[str, Any] | None = None, prefix: str = "") -> bool:
        target = self.node if node is None else node
        options = spec.split("|")
        if any(has_value(target.get(o)) for o in options):
            return True
        label = prefix + (" or ".join(options))
        kind = "required" if severity == "error" else "recommended"
        self.add(severity, label, f"Missing {kind} property '{label}'.")
        return False

    def recommend(self, *specs: str, node: dict[str, Any] | None = None, prefix: str = "") -> None:
        for s in specs:
            self.need(s, "warning", node=node, prefix=prefix)

    def date(self, prop: str, node: dict[str, Any] | None = None) -> None:
        target = self.node if node is None else node
        for v in as_list(target.get(prop)):
            if isinstance(v, str) and v.strip() and not _ISO_DATE.match(v.strip()):
                self.add("warning", prop, f"'{prop}' should be an ISO 8601 date, got '{v[:40]}'.")

    def duration(self, prop: str) -> None:
        v = self.node.get(prop)
        if isinstance(v, str) and v.strip() and not _ISO_DURATION.match(v.strip()):
            self.add("warning", prop, f"'{prop}' should be an ISO 8601 duration such as PT1H30M, got '{v[:40]}'.")


def _is_ref(v: Any) -> bool:
    return isinstance(v, dict) and set(v.keys()) <= {"@id"}


def _check_offers(c: Checker, offers: Any, prefix: str = "offers") -> None:
    items = [o for o in as_list(offers) if isinstance(o, dict) and not _is_ref(o)]
    if not items:
        return
    for i, o in enumerate(items[:20]):
        p = f"{prefix}[{i}]." if len(items) > 1 else f"{prefix}."
        types = type_names(o)
        if "AggregateOffer" in types:
            c.need("lowPrice|price", node=o, prefix=p)
            c.need("priceCurrency", node=o, prefix=p)
            c.recommend("highPrice", "offerCount", node=o, prefix=p)
            continue
        specs = [s for s in as_list(o.get("priceSpecification")) if isinstance(s, dict)]
        has_price = has_value(o.get("price")) or any(has_value(s.get("price")) for s in specs)
        has_cur = has_value(o.get("priceCurrency")) or any(has_value(s.get("priceCurrency")) for s in specs)
        if not has_price:
            c.add("error", p + "price", f"Missing required property '{p}price'.")
        if not has_cur:
            c.add("error", p + "priceCurrency", f"Missing required property '{p}priceCurrency'.")
        price = o.get("price")
        if isinstance(price, str) and price.strip() and not re.match(r"^\d+(\.\d+)?$", price.strip()):
            c.add("warning", p + "price", "Price should be a plain number with a dot as decimal separator.")
        c.recommend("availability", node=o, prefix=p)
        c.date("priceValidUntil", node=o)


def _check_rating(c: Checker, rating: Any) -> None:
    if not isinstance(rating, dict) or _is_ref(rating):
        return
    c.need("ratingValue", node=rating, prefix="aggregateRating.")
    c.need("ratingCount|reviewCount", node=rating, prefix="aggregateRating.")


def _check_reviews(c: Checker, reviews: Any) -> None:
    for i, r in enumerate([r for r in as_list(reviews) if isinstance(r, dict) and not _is_ref(r)][:10]):
        p = f"review[{i}]."
        c.need("author", node=r, prefix=p)
        c.need("reviewRating", node=r, prefix=p)
        rr = r.get("reviewRating")
        if isinstance(rr, dict):
            c.need("ratingValue", node=rr, prefix=p + "reviewRating.")


def check_article(c: Checker) -> None:
    # Google lists no strictly required Article properties; all are recommended.
    c.recommend("headline", "image", "datePublished", "author")
    c.recommend("dateModified")
    for a in as_list(c.node.get("author")):
        if isinstance(a, dict) and not _is_ref(a):
            c.need("name", "warning", node=a, prefix="author.")
        elif isinstance(a, str):
            c.add("warning", "author", "author should be a Person or Organization object, not a plain string.")
    h = c.node.get("headline")
    if isinstance(h, str) and len(h) > 110:
        c.add("warning", "headline", f"headline is {len(h)} characters; keep it short (the old limit was 110).")
    c.date("datePublished")
    c.date("dateModified")


def check_product(c: Checker) -> None:
    c.need("name")
    if not any(has_value(c.node.get(k)) for k in ("offers", "review", "aggregateRating")):
        c.add("error", "offers or review or aggregateRating",
              "Product needs at least one of 'offers', 'review' or 'aggregateRating'.")
    _check_offers(c, c.node.get("offers"))
    _check_rating(c, c.node.get("aggregateRating"))
    _check_reviews(c, c.node.get("review"))
    c.recommend("image", "description", "brand", "sku|gtin|gtin8|gtin12|gtin13|gtin14|mpn")


def check_organization(c: Checker) -> None:
    c.recommend("name", "url", "logo")
    c.recommend("sameAs")


def check_local_business(c: Checker) -> None:
    c.need("name")
    c.need("address")
    addr = c.node.get("address")
    if isinstance(addr, dict) and not _is_ref(addr):
        c.recommend("streetAddress", "addressLocality", "postalCode", "addressCountry", node=addr, prefix="address.")
    c.recommend("telephone", "url", "geo", "openingHoursSpecification|openingHours", "image")
    if set(type_names(c.node)) & {"Restaurant", "CafeOrCoffeeShop", "Bakery", "BarOrPub", "FastFoodRestaurant",
                                  "FoodEstablishment"}:
        c.recommend("servesCuisine", "priceRange", "menu|hasMenu")
    _check_rating(c, c.node.get("aggregateRating"))


def check_breadcrumbs(c: Checker) -> None:
    items = as_list(c.node.get("itemListElement"))
    if not items:
        c.add("error", "itemListElement", "BreadcrumbList needs at least one ListItem in 'itemListElement'.")
        return
    for i, it in enumerate(items):
        if not isinstance(it, dict):
            continue
        p = f"itemListElement[{i}]."
        if not has_value(it.get("position")):
            c.add("error", p + "position", f"Missing required property '{p}position'.")
        named = has_value(it.get("name")) or (isinstance(it.get("item"), dict) and has_value(it["item"].get("name")))
        if not named:
            c.add("error", p + "name", f"Missing required property '{p}name'.")
        if i < len(items) - 1 and not has_value(it.get("item")):
            c.add("error", p + "item", f"Missing required property '{p}item' (only the last item may omit it).")


def check_faq(c: Checker) -> None:
    qs = as_list(c.node.get("mainEntity"))
    if not qs:
        c.add("error", "mainEntity", "FAQPage needs Question items in 'mainEntity'.")
        return
    for i, q in enumerate(qs):
        if not isinstance(q, dict) or _is_ref(q):
            continue
        p = f"mainEntity[{i}]."
        if not has_value(q.get("name")):
            c.add("error", p + "name", f"Missing required property '{p}name'.")
        ans = (as_list(q.get("acceptedAnswer")) or [None])[0]
        if not isinstance(ans, dict) or not has_value(ans.get("text")):
            c.add("error", p + "acceptedAnswer.text", f"Missing required property '{p}acceptedAnswer.text'.")
    c.add("notice", "FAQPage", "Since 2023 Google shows FAQ rich results only for well-known government "
          "and health sites; the markup is still valid elsewhere.")


def check_howto(c: Checker) -> None:
    c.need("name")
    c.need("step")
    for i, s in enumerate(as_list(c.node.get("step"))[:50]):
        if isinstance(s, dict) and "HowToStep" in type_names(s) and not has_value(s.get("text")) \
                and not has_value(s.get("itemListElement")):
            c.add("error", f"step[{i}].text", f"Missing required property 'step[{i}].text'.")
    c.recommend("image", "totalTime", "supply", "tool")
    c.duration("totalTime")
    c.add("notice", "HowTo", "Google retired HowTo rich results in 2023; the markup no longer produces them.")


def check_event(c: Checker) -> None:
    c.need("name")
    c.need("startDate")
    c.need("location")
    c.date("startDate")
    c.date("endDate")
    for loc in as_list(c.node.get("location")):
        if isinstance(loc, dict) and not _is_ref(loc):
            lt = type_names(loc)
            if "VirtualLocation" in lt:
                c.need("url", node=loc, prefix="location.")
            else:
                c.need("address", node=loc, prefix="location.")
                c.recommend("name", node=loc, prefix="location.")
    c.recommend("description", "endDate", "eventStatus", "eventAttendanceMode", "image", "offers", "organizer",
                "performer")
    if has_value(c.node.get("offers")):
        for o in [o for o in as_list(c.node.get("offers")) if isinstance(o, dict)][:10]:
            c.recommend("price", "priceCurrency", "availability", "url", "validFrom", node=o, prefix="offers.")


def check_recipe(c: Checker) -> None:
    c.need("name")
    c.need("image")
    c.recommend("author", "datePublished", "description", "recipeIngredient", "recipeInstructions",
                "totalTime|cookTime", "prepTime", "recipeYield", "recipeCategory", "recipeCuisine", "keywords",
                "nutrition", "aggregateRating", "video")
    for d in ("totalTime", "cookTime", "prepTime"):
        c.duration(d)
    c.date("datePublished")
    _check_rating(c, c.node.get("aggregateRating"))


def check_video(c: Checker) -> None:
    c.need("name")
    c.need("thumbnailUrl")
    c.need("uploadDate")
    c.date("uploadDate")
    c.recommend("description", "contentUrl|embedUrl", "duration")
    c.duration("duration")


def check_job(c: Checker) -> None:
    c.need("title")
    c.need("description")
    c.need("datePosted")
    c.need("hiringOrganization")
    remote = any(isinstance(v, str) and v.upper() == "TELECOMMUTE" for v in as_list(c.node.get("jobLocationType")))
    if remote:
        c.need("applicantLocationRequirements")
    else:
        c.need("jobLocation")
    c.recommend("validThrough", "employmentType", "baseSalary", "identifier", "directApply")
    c.date("datePosted")
    c.date("validThrough")
    org = c.node.get("hiringOrganization")
    if isinstance(org, dict) and not _is_ref(org):
        c.need("name", node=org, prefix="hiringOrganization.")


def check_software(c: Checker) -> None:
    c.need("name")
    if not has_value(c.node.get("offers")):
        c.add("error", "offers.price", "Missing required property 'offers.price' (use 0 for free apps).")
    else:
        _check_offers(c, c.node.get("offers"))
    if not has_value(c.node.get("aggregateRating")) and not has_value(c.node.get("review")):
        c.add("error", "aggregateRating or review",
              "SoftwareApplication needs 'aggregateRating' or 'review' for a rich result.")
    _check_rating(c, c.node.get("aggregateRating"))
    c.recommend("applicationCategory", "operatingSystem")


FAMILIES: list[tuple[str, set[str], Callable[[Checker], None]]] = [
    ("Article", ARTICLE_TYPES, check_article),
    ("Product", PRODUCT_TYPES, check_product),
    ("LocalBusiness", LOCAL_TYPES, check_local_business),
    ("Organization", ORG_TYPES, check_organization),
    ("BreadcrumbList", {"BreadcrumbList"}, check_breadcrumbs),
    ("FAQPage", {"FAQPage"}, check_faq),
    ("HowTo", {"HowTo"}, check_howto),
    ("Event", EVENT_TYPES, check_event),
    ("Recipe", {"Recipe"}, check_recipe),
    ("VideoObject", {"VideoObject"}, check_video),
    ("JobPosting", {"JobPosting"}, check_job),
    ("SoftwareApplication", SOFTWARE_TYPES, check_software),
]


def check_node(node: dict[str, Any]) -> dict[str, Any]:
    types = type_names(node)
    c = Checker(node)
    families: list[str] = []
    if not types and not node.get("@id"):
        c.add("warning", "@type", "Entity has no @type.")
    tset = set(types)
    for name, members, fn in FAMILIES:
        if tset & members:
            # LocalBusiness is also an Organization; check it once.
            if name == "Organization" and "LocalBusiness" in families:
                continue
            families.append(name)
            fn(c)
    errors = sum(1 for i in c.issues if i["severity"] == "error")
    return {
        "types": types,
        "id": node.get("@id") if isinstance(node.get("@id"), str) else None,
        "checked_as": families,
        "rich_result_ready": (errors == 0) if families else None,
        "issues": c.issues,
    }


def _locate(text: str, exc: json.JSONDecodeError) -> dict[str, Any]:
    return {"message": exc.msg, "line": exc.lineno, "column": exc.colno, "position": exc.pos}


def _strip_wrappers(text: str) -> str:
    t = text.strip()
    t = re.sub(r"^<!--", "", t)
    t = re.sub(r"-->$", "", t)
    t = re.sub(r"^//\s*<!\[CDATA\[", "", t)
    t = re.sub(r"//\s*\]\]>$", "", t)
    return t.strip()


def analyze_blocks(blocks: list[str]) -> dict[str, Any]:
    out_blocks = []
    type_counts: dict[str, int] = {}
    errors = warnings = 0
    for i, raw in enumerate(blocks):
        block: dict[str, Any] = {"index": i + 1, "types": [], "parse_error": None, "issues": [], "entities": []}
        text = _strip_wrappers(raw or "")
        data: Any = None
        if not text:
            block["parse_error"] = {"message": "empty JSON-LD block"}
        else:
            try:
                data = json.loads(text)
            except json.JSONDecodeError as exc:
                block["parse_error"] = _locate(text, exc)
        if block["parse_error"]:
            errors += 1
            block["issues"].append({"severity": "error", "property": None,
                                    "message": f"JSON parse error: {block['parse_error']['message']}"})
        if data is not None:
            roots = as_list(data)

            def ctx_ok(d: Any) -> bool:
                ctx = d.get("@context") if isinstance(d, dict) else None
                return bool(re.search(r"schema\.org", json.dumps(ctx or ""), re.I))

            if not all(ctx_ok(r) for r in roots):
                block["issues"].append({"severity": "warning", "property": "@context",
                                        "message": "@context should reference https://schema.org."})
                warnings += 1
            for node in schema_nodes(data):
                res = check_node(node)
                for t in res["types"]:
                    type_counts[t] = type_counts.get(t, 0) + 1
                block["types"].extend(res["types"])
                block["entities"].append(res)
                for iss in res["issues"]:
                    if iss["severity"] == "error":
                        errors += 1
                    elif iss["severity"] == "warning":
                        warnings += 1
        block["types"] = sorted(set(block["types"]))
        out_blocks.append(block)
    return {
        "block_count": len(blocks),
        "types_found": type_counts,
        "errors": errors,
        "warnings": warnings,
        "blocks": out_blocks,
    }


def validate(json_ld: str | None = None, html: str | None = None, url: str | None = None) -> dict[str, Any]:
    """Analyse JSON-LD given as raw JSON text, or extracted from HTML."""
    if html is not None:
        blocks = extract_jsonld(html)
        source = "page"
    else:
        text = (json_ld or "").strip()
        if text.startswith("<"):
            blocks = extract_jsonld(text)
            source = "html_snippet"
        else:
            blocks = [text]
            source = "json_ld"
    result = analyze_blocks(blocks)
    result["source"] = source
    result["rich_results_test_url"] = rich_results_test_url(url)
    result["schema_validator_url"] = schema_validator_url(url)
    result["disclaimer"] = DISCLAIMER
    return result
