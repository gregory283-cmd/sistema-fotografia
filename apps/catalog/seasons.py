from datetime import date, timedelta

from django.utils import timezone

from .models import PortfolioSettings


SEASON_CATEGORY_SLUGS = {
    PortfolioSettings.SeasonMode.HALLOWEEN: "halloween",
    PortfolioSettings.SeasonMode.CHRISTMAS: "navidad",
    PortfolioSettings.SeasonMode.EASTER: "semana-santa",
    PortfolioSettings.SeasonMode.VALENTINES: "amor-amistad",
}


def easter_sunday(year):
    """Return Easter Sunday using the Gregorian computus."""
    century = year // 100
    year_of_century = year % 100
    epact = (19 * (year % 19) + century - century // 4 - (century - (century + 8) // 25 + 1) // 3 + 15) % 30
    weekday = (32 + 2 * (century % 4) + 2 * (year_of_century // 4) - epact - year_of_century % 4) % 7
    correction = (year % 19 + 11 * epact + 22 * weekday) // 451
    month = (epact + weekday - 7 * correction + 114) // 31
    day = (epact + weekday - 7 * correction + 114) % 31 + 1
    return date(year, month, day)


def automatic_season(today=None):
    today = today or timezone.localdate()
    if date(today.year, 2, 1) <= today <= date(today.year, 2, 14):
        return PortfolioSettings.SeasonMode.VALENTINES
    if date(today.year, 10, 25) <= today <= date(today.year, 10, 31):
        return PortfolioSettings.SeasonMode.HALLOWEEN
    if date(today.year, 12, 1) <= today <= date(today.year, 12, 31):
        return PortfolioSettings.SeasonMode.CHRISTMAS
    easter = easter_sunday(today.year)
    if easter - timedelta(days=7) <= today <= easter:
        return PortfolioSettings.SeasonMode.EASTER
    return PortfolioSettings.SeasonMode.CLASSIC


def active_season(mode=PortfolioSettings.SeasonMode.AUTOMATIC, today=None):
    if mode == PortfolioSettings.SeasonMode.AUTOMATIC:
        return automatic_season(today)
    if mode in PortfolioSettings.SeasonMode.values:
        return mode
    return PortfolioSettings.SeasonMode.CLASSIC