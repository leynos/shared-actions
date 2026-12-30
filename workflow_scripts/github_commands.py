"""Encode dynamic annotation components using the Actions toolkit protocol."""


def escape_data(value: str) -> str:
    """Escape a workflow command message once.

    Parameters
    ----------
    value : str
        Literal data, without the command prefix.

    Returns
    -------
    str
        Data safe to append after the command separator.

    Examples
    --------
    >>> escape_data("50%: done")
    '50%25: done'
    """
    return value.replace("%", "%25").replace("\r", "%0D").replace("\n", "%0A")


def escape_property(value: str) -> str:
    """Escape a single command property, including its reserved separators.

    Parameters
    ----------
    value : str
        Literal property value, such as a file name or title.

    Returns
    -------
    str
        Encoded data for one property.

    Examples
    --------
    >>> escape_property("path:a,b")
    'path%3Aa%2Cb'
    """
    return escape_data(value).replace(":", "%3A").replace(",", "%2C")
