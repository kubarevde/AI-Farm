"""Conservative daily USD-micro reserves, persisted before any paid request."""
from .management import Problem

FIELDS=("daily_usd_micro","input_usd_micro_per_million","output_usd_micro_per_million")


def configure(config,local):
    for name in FIELDS:
        if name in config and (type(config[name]) is not int or not 1<=config[name]<=10**11):
            raise ValueError("Некорректный денежный лимит или тариф: "+name)
    profile=config.get("profile_daily_usd_micro")
    if profile is not None and (type(profile) is not int or not 1<=profile<=10**11):
        raise ValueError("Проверьте profile_daily_usd_micro.")
    config["metered_remote"]=not local
    return local or (config.get("approved") is True and all(name in config for name in FIELDS))


def quote(config,input_tokens,output_tokens):
    if not config.get("metered_remote"):
        return 0
    return (input_tokens*config[FIELDS[1]]+output_tokens*config[FIELDS[2]]+999999)//1000000


def reserve(db,config,day,input_tokens,output_tokens,*,source=None,project=None,monthly=None):
    charge=quote(config,input_tokens,output_tokens)
    if not config.get("metered_remote"):
        return 0
    if monthly is not None:
        month=day[:7]+"%"
        total=db.execute("SELECT coalesce(sum(cost_micro),0) FROM runs WHERE day LIKE ?",(month,)).fetchone()[0]
        if total+charge>monthly:
            raise Problem("Исчерпан месячный бюджет установки.",409)
        cap=db.execute("SELECT monthly_micro FROM project_caps WHERE project=?",(project,)).fetchone()
        if cap:
            total=db.execute("SELECT coalesce(sum(cost_micro),0) FROM runs WHERE day LIKE ? AND project=?",
                             (month,project)).fetchone()[0]
            if total+charge>cap[0]:
                raise Problem("Исчерпан месячный бюджет проекта.",409)
    # Shared installation ceiling: changing an alias/source cannot reset the ledger.
    spent=db.execute("SELECT coalesce(sum(cost_micro),0) FROM runs WHERE day=?",(day,)).fetchone()[0]
    if spent+charge>config[FIELDS[0]]:
        raise Problem("Дневного денежного лимита недостаточно для резерва.",409)
    if source is not None and config.get("profile_daily_usd_micro"):
        profile=db.execute("SELECT coalesce(sum(cost_micro),0) FROM runs WHERE day=? AND source=?",(day,source)).fetchone()[0]
        if profile+charge>config["profile_daily_usd_micro"]:
            raise Problem("Денежный лимит профиля исчерпан.",409)
    return charge


def settle(config,reserved,reported):
    if not reserved or reported is None:
        return reserved
    # Some responses report only total usage. Never release ambiguous reserves.
    upper=max(config[FIELDS[1]],config[FIELDS[2]])
    return max(reserved,(reported*upper+999999)//1000000)
