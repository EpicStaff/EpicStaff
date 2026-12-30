"""How a LibreOffice Calc file stores the formulas that people type.

`=SUM(Costs!A1:A2,1)` is `of:=SUM([$Costs.A1:.A2];1)` in the file, and many functions have
another name there. LibreOffice shows an error for a formula stored the way it was typed.
"""

import re

from epicstaff_common.office import MAX_ROW, OfficeToolError

STORED_PREFIX = "of:="

# The functions of LibreOffice 26.8 by what comes before their name in the file.
_FUNCTIONS = {
    "": """
        ABS ACCRINT ACCRINTM ACOS ACOSH ACOT ACOTH ADDRESS AMORDEGRC AMORLINC AND ARABIC AREAS
        ASC ASIN ASINH ATAN ATAN2 ATANH AVEDEV AVERAGE AVERAGEA AVERAGEIF AVERAGEIFS BASE
        BESSELI BESSELJ BESSELK BESSELY BETADIST BETAINV BIN2DEC BIN2HEX BIN2OCT
        BINOM.DIST.RANGE BINOMDIST BITAND BITLSHIFT BITOR BITRSHIFT BITXOR CEILING CELL CHAR
        CHISQDIST CHISQINV CHOOSE CLEAN CODE COLUMN COLUMNS COMBIN COMBINA COMPLEX CONCATENATE
        CONFIDENCE CONVERT CORREL COS COSH COT COTH COUNT COUNTA COUNTBLANK COUNTIF COUNTIFS
        COUPDAYBS COUPDAYS COUPDAYSNC COUPNCD COUPNUM COUPPCD COVAR CRITBINOM CSC CSCH CUMIPMT
        CUMPRINC DATE DATEDIF DATEVALUE DAVERAGE DAY DAYS DAYS360 DB DCOUNT DCOUNTA DDB
        DEC2BIN DEC2HEX DEC2OCT DECIMAL DEGREES DELTA DEVSQ DGET DISC DMAX DMIN DOLLAR DOLLARDE
        DOLLARFR DPRODUCT DSTDEV DSTDEVP DSUM DURATION DVAR DVARP EASTERSUNDAY EDATE EFFECT
        EOMONTH ERF ERFC ERROR.TYPE EUROCONVERT EVEN EXACT EXP EXPONDIST FACT FACTDOUBLE FALSE
        FIND FINDB FISHER FISHERINV FIXED FLOOR FORECAST FORMULA FREQUENCY FTEST FV FVSCHEDULE
        GAMMA GAMMADIST GAMMAINV GAMMALN GAUSS GCD GEOMEAN GESTEP GETPIVOTDATA GROWTH HARMEAN
        HEX2BIN HEX2DEC HEX2OCT HLOOKUP HOUR HYPGEOMDIST IF IFERROR IFNA IMABS
        IMAGINARY IMARGUMENT IMCONJUGATE IMCOS IMCOSH IMCOT IMCSC IMCSCH IMDIV IMEXP IMLN
        IMLOG10 IMLOG2 IMPOWER IMPRODUCT IMREAL IMSEC IMSECH IMSIN IMSINH IMSQRT IMSUB IMSUM
        IMTAN INDEX INFO INT INTERCEPT INTRATE IPMT IRR ISBLANK ISERR ISERROR ISEVEN
        ISFORMULA ISLOGICAL ISNA ISNONTEXT ISNUMBER ISODD ISOWEEKNUM ISPMT ISREF ISTEXT JIS KURT
        LARGE LCM LEFT LEFTB LEN LENB LINEST LN LOG LOG10 LOGEST LOGINV LOGNORMDIST LOOKUP LOWER
        MATCH MAX MAXA MDETERM MDURATION MEDIAN MID MIDB MIN MINA MINUTE MINVERSE MIRR MMULT MOD
        MODE MONTH MROUND MULTINOMIAL MULTIPLE.OPERATIONS MUNIT MVALUE N NA NEG NEGBINOMDIST
        NETWORKDAYS NOMINAL NORMDIST NORMINV NOT NOW NPER NPV NUMBERVALUE OCT2BIN OCT2DEC
        OCT2HEX ODD ODDFPRICE ODDFYIELD ODDLPRICE ODDLYIELD OFFSET OR PDURATION PEARSON
        PERCENTILE PERCENTRANK PERMUT PERMUTATIONA PHI PI PMT POISSON POWER PPMT PRICE PRICEDISC
        PRICEMAT PROB PRODUCT PROPER PV QUARTILE QUOTIENT RADIANS RAND RANDBETWEEN RANK RATE
        RECEIVED REPLACE REPLACEB REPT RIGHT RIGHTB ROMAN ROUND ROUNDDOWN ROUNDUP ROW ROWS RRI
        RSQ SEARCH SEARCHB SEC SECH SECOND SERIESSUM SHEET SHEETS SIGN SIN SINH SKEW SKEWP SLN
        SLOPE SMALL SQRT SQRTPI STANDARDIZE STDEV STDEVA STDEVP STDEVPA STEYX SUBSTITUTE
        SUBTOTAL SUM SUMIF SUMIFS SUMPRODUCT SUMSQ SUMX2MY2 SUMX2PY2 SUMXMY2 SYD T TAN TANH
        TBILLEQ TBILLPRICE TBILLYIELD TEXT TIME TIMEVALUE TINV TODAY TRANSPOSE TREND TRIM
        TRIMMEAN TRUE TRUNC TTEST TYPE UNICHAR UNICODE UPPER VALUE VAR VARA VARP VARPA VDB
        VLOOKUP WEEKDAY WEEKNUM WEIBULL WORKDAY XIRR XNPV XOR YEAR YEARFRAC YIELD YIELDDISC
        YIELDMAT ZTEST
    """,
    "COM.MICROSOFT.": """
        AGGREGATE BAHTTEXT BETA.DIST BETA.INV BINOM.DIST BINOM.INV CEILING.MATH CEILING.PRECISE
        CHISQ.DIST CHISQ.DIST.RT CHISQ.INV CHISQ.INV.RT CHISQ.TEST CHOOSECOLS CHOOSEROWS CONCAT
        CONFIDENCE.NORM CONFIDENCE.T COVARIANCE.P COVARIANCE.S DROP ENCODEURL ERF.PRECISE
        ERFC.PRECISE EXPAND EXPON.DIST F.DIST.RT F.INV.RT F.TEST FILTER FILTERXML FLOOR.MATH
        FLOOR.PRECISE FORECAST.ETS.SEASONALITY FORECAST.LINEAR GAMMA.DIST GAMMA.INV
        GAMMALN.PRECISE HSTACK HYPGEOM.DIST IFS ISO.CEILING LET LOGNORM.DIST LOGNORM.INV MAXIFS
        MINIFS MODE.MULT MODE.SNGL NEGBINOM.DIST NETWORKDAYS.INTL NORM.DIST NORM.INV NORM.S.DIST
        NORM.S.INV PERCENTILE.EXC PERCENTILE.INC PERCENTRANK.EXC PERCENTRANK.INC POISSON.DIST
        QUARTILE.EXC QUARTILE.INC RANDARRAY RANK.AVG RANK.EQ SEQUENCE SORT SORTBY STDEV.P
        STDEV.S SWITCH T.DIST T.DIST.2T T.DIST.RT T.INV T.INV.2T T.TEST TAKE TEXTAFTER
        TEXTBEFORE TEXTJOIN TEXTSPLIT TOCOL TOROW UNIQUE VAR.P VAR.S VSTACK WEBSERVICE
        WEIBULL.DIST WORKDAY.INTL WRAPCOLS WRAPROWS XLOOKUP XMATCH Z.TEST
    """,
    "LEGACY.": "CHIDIST CHIINV CHITEST FDIST FINV NORMSDIST NORMSINV TDIST",
    "ORG.LIBREOFFICE.": """
        COLOR FORECAST.ETS.MULT FORECAST.ETS.PI.MULT FORECAST.ETS.STAT.MULT FOURIER RAND.NV
        RANDBETWEEN.NV RAWSUBTRACT REGEX ROUNDSIG
    """,
    "ORG.OPENOFFICE.": """
        CURRENT DAYSINMONTH DAYSINYEAR ERRORTYPE GOALSEEK ISLEAPYEAR MONTHS MULTIRANGE STYLE
        WEEKS WEEKSINYEAR YEARS
    """,
}
_STORED_NAMES = {
    "B": "BINOM.DIST.RANGE",
    "CEILING.XCL": "COM.MICROSOFT.CEILING",
    "F.DIST": "FDIST",
    "F.INV": "FINV",
    "FLOOR.XCL": "COM.MICROSOFT.FLOOR",
    "FORECAST.ETS.ADD": "COM.MICROSOFT.FORECAST.ETS",
    "FORECAST.ETS.PI.ADD": "COM.MICROSOFT.FORECAST.ETS.CONFINT",
    "FORECAST.ETS.STAT.ADD": "COM.MICROSOFT.FORECAST.ETS.STAT",
    "OPT_BARRIER": "COM.SUN.STAR.SHEET.ADDIN.PRICINGFUNCTIONS.GETOPTBARRIER",
    "OPT_PROB_HIT": "COM.SUN.STAR.SHEET.ADDIN.PRICINGFUNCTIONS.GETOPTPROBHIT",
    "OPT_PROB_INMONEY": "COM.SUN.STAR.SHEET.ADDIN.PRICINGFUNCTIONS.GETOPTPROBINMONEY",
    "OPT_TOUCH": "COM.SUN.STAR.SHEET.ADDIN.PRICINGFUNCTIONS.GETOPTTOUCH",
    "ROT13": "COM.SUN.STAR.SHEET.ADDIN.DATEFUNCTIONS.GETROT13",
    **{name: prefix + name for prefix, names in _FUNCTIONS.items() for name in names.split()},
}
_TYPED_NAMES = {stored: typed for typed, stored in _STORED_NAMES.items()}
# LibreOffice reads these functions with and without it, and saves them without.
_OPTIONAL_PREFIX = "COM.SUN.STAR.SHEET.ADDIN.ANALYSIS.GET"

# They fetch or link to something outside, or build a reference to any place from text.
_OUTSIDE_FUNCTIONS = {"WEBSERVICE", "COM.MICROSOFT.WEBSERVICE", "HYPERLINK", "DDE", "INDIRECT"}

# A quoted sheet name can't hold these characters; the path of another file does.
_SHEET = r"\$?(?:'(?:[^'\[\]*?:/\\]|'')+'|[\w.]+)"
_COLUMN = r"\$?(?:[A-Z]{1,2}|[A-W][A-Z]{2}|X[A-E][A-Z]|XF[A-D])"
_ROW = r"\$?[1-9][0-9]*"
_CELL = _COLUMN + _ROW
_CORNER = r"[$A-Z0-9]+"
_AREA = "|".join(
    [rf"{corner}:(?:{_SHEET}[!.])?{corner}" for corner in (_CELL, _COLUMN, _ROW)] + [_CELL]
)
_TEXT = r'"(?:[^"]|"")*"'
_ERROR_VALUE = r"\#N/A|\#[A-Z0-9/]+[!?]"

# The first kind that matches wins.
_TYPED_TOKEN = re.compile(
    rf"""
    (?P<space>\s+)
    |(?P<function>[^\W\d][\w.]*)\s*\(
    |(?P<reference>(?:{_SHEET}(?::{_SHEET})?!|{_SHEET}\.)?(?:{_AREA})(?![\w.(!]))
    |(?P<value>{_TEXT}|(?:\d+\.?\d*|\.\d+)(?:E[+-]?\d+)?|[^\W\d][\w.]*|{_ERROR_VALUE})
    |(?P<sign>[+-])
    |(?P<operator><=|>=|<>|[*/^&=<>:])
    |(?P<percent>%)
    |(?P<separator>[,;])
    |(?P<open>\()
    |(?P<close>\))
    """,
    re.VERBOSE | re.IGNORECASE,
)
_TYPED_SHEET_RANGE = re.compile(rf"({_SHEET}):({_SHEET})!")
_TYPED_CORNER = re.compile(rf"(?:({_SHEET})[!.])?({_CORNER})(?=:|$)", re.IGNORECASE)
_QUOTED = re.compile(r"'(?:[^']|'')*'#?")

_STORED_TOKEN = re.compile(
    rf"""
    (?P<unchanged>{_TEXT}|{_ERROR_VALUE}|[\s\d().+*/^&=<>%:-]+)
    |(?P<function>[^\W\d][\w.]*)(?=\s*\()
    |(?P<name>[^\W\d][\w.]*)
    |(?P<separator>;)
    |\[(?P<sheet>{_SHEET})?\.(?P<first>{_CORNER})
        (?::(?P<last_sheet>{_SHEET})?\.(?P<last>{_CORNER}))?\]
    """,
    re.VERBOSE,
)


def stored_formula(typed: str) -> str:
    """Return a typed formula in the form of the file.

    Both ways to type are fine: `=SUM(Costs!A1,2)` of Excel and `=SUM(Costs.A1;2)` of LibreOffice.

    Raises:
        OfficeToolError: LibreOffice couldn't read the formula, or it reaches outside the
            spreadsheet.
    """
    stored = []
    # For each open bracket: does it hold the arguments of a function?
    open_brackets: list[bool] = []
    previous = ""
    position = 1
    while position < len(typed):
        token = _TYPED_TOKEN.match(typed, position)
        if token is None:
            raise _refusal(typed, position)
        position = token.end()
        kind, text = token.lastgroup, token[token.lastgroup]
        if kind == "space":
            stored.append(text)
            continue

        has_operand = previous in ("value", "reference", "close", "percent")
        in_function = bool(open_brackets) and open_brackets[-1]
        ends_argument = has_operand or previous in ("function", "separator")
        fits = {
            "sign": True,
            "operator": has_operand,
            "percent": has_operand,
            "separator": in_function and ends_argument,
            "close": bool(open_brackets) and ends_argument,
        }
        if not fits.get(kind, not has_operand):
            raise _unreadable(typed)

        if kind == "function":
            stored.append(f"{_stored_name(text, typed)}(")
        elif kind == "reference":
            stored.append(_stored_reference(text, typed))
        else:
            stored.append(";" if kind == "separator" else text)
        if kind in ("function", "open"):
            open_brackets.append(kind == "function")
        elif kind == "close":
            open_brackets.pop()
        previous = kind
    if open_brackets or previous not in ("value", "reference", "close", "percent"):
        raise _unreadable(typed)
    return STORED_PREFIX + "".join(stored)


def shown_formula(stored: str) -> str:
    """Return a formula of the file as people type it, or as stored when it can't be translated."""
    if not stored.startswith(STORED_PREFIX):
        return stored
    formula = stored.removeprefix("of:")
    shown = ["="]
    position = 1
    while position < len(formula):
        token = _STORED_TOKEN.match(formula, position)
        if token is None:
            return formula
        position = token.end()
        if token["function"]:
            name = token["function"].removeprefix(_OPTIONAL_PREFIX)
            shown.append(_TYPED_NAMES.get(name, name))
        elif token["first"]:
            shown.append(_shown_reference(token))
        else:
            shown.append("," if token["separator"] else token[0])
    return "".join(shown)


def _stored_name(function: str, formula: str) -> str:
    name = function.upper()
    if name in _OUTSIDE_FUNCTIONS:
        raise _outside(formula)
    stored = _STORED_NAMES.get(name) or (name if name in _TYPED_NAMES else None)
    if stored is None:
        raise OfficeToolError(
            f"Nothing was written: LibreOffice has no function {function[:100]}. Use the English "
            "names of its functions."
        )
    return stored


def _stored_reference(typed: str, formula: str) -> str:
    sheets = _TYPED_SHEET_RANGE.match(typed)
    if sheets:
        first, _, last = typed[sheets.end() :].partition(":")
        corners = [(sheets[1], first), (sheets[2], last or first)]
    else:
        corners = _TYPED_CORNER.findall(typed)
    # A float, because int refuses a text with thousands of digits.
    if any(float(re.sub(r"\D", "", corner) or 0) > MAX_ROW for _, corner in corners):
        raise _unreadable(formula)
    stored = [
        (f"${_quoted_if_needed(sheet)}" if sheet else "") + f".{corner.upper()}"
        for sheet, corner in corners
    ]
    return f"[{':'.join(stored)}]"


def _shown_reference(token: re.Match) -> str:
    sheet, last_sheet = (
        _quoted_if_needed(name) if name else "" for name in token.group("sheet", "last_sheet")
    )
    area = ":".join(filter(None, token.group("first", "last")))
    if last_sheet in ("", sheet):
        return f"{sheet}!{area}" if sheet else area
    if not sheet:
        return f"{token['first']}:{last_sheet}.{token['last']}"
    return f"{sheet}:{last_sheet}!{area}"


def _quoted_if_needed(sheet: str) -> str:
    """Return the name of a sheet from a formula without the $, and in quotes only if it needs them."""
    name = sheet.removeprefix("$")
    if name.startswith("'"):
        name = name[1:-1].replace("''", "'")
    if re.fullmatch(r"[^\W\d]\w*", name):
        return name
    return "'" + name.replace("'", "''") + "'"


def _refusal(formula: str, position: int) -> OfficeToolError:
    """Tell what is wrong with a formula that has no known part at this position."""
    quoted = _QUOTED.match(formula, position)
    if formula[position] in "[|" or (quoted and re.search(r"[\[\]/\\:]|#$", quoted[0])):
        return _outside(formula)
    return _unreadable(formula)


def _outside(formula: str) -> OfficeToolError:
    return OfficeToolError(
        f"Nothing was written: the formula {formula[:100]} reaches outside the spreadsheet, or can "
        "do that: WEBSERVICE, HYPERLINK, DDE, INDIRECT, | and references with [ ] or a path are "
        "not allowed."
    )


def _unreadable(formula: str) -> OfficeToolError:
    return OfficeToolError(
        f"Nothing was written: the formula {formula[:100]} can't be read. Its quotes and brackets "
        "must match, and lists in { }, a space between two ranges and lists of ranges in brackets "
        "are not supported. Type it like =SUM(Costs!A1:A3,2)."
    )
