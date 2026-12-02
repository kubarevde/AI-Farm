"""Authenticated Chromium onboarding against a disposable loopback HTTP gateway."""
import argparse
from datetime import datetime, timezone
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
from unittest.mock import patch

from playwright.sync_api import expect, sync_playwright

from provider_fixture import Fixture,fixtures
from test_orchestration import example

KEY="browser-fixture-credential"


def server(folder, curriculum=False, port=0):
    from academy import __main__, core
    gateway=Fixture(KEY)
    gateway.models.insert(1,{"id":"invalid model id"})
    gateway.reply=lambda value: example() if "operations" in value else (
        {"ids":core.solve("planner",value["input"]),"method":"Сверить зависимости"} if "input" in value else {"value":"7","citation":1})
    if curriculum:
        def reply(data):
            if "input" not in data:
                return {"value":"7","citation":1}
            ids=core.solve("clerk",data["input"])
            if data["input"]["records"][0]["id"].startswith("K-") and data["model_role"]=="student" and not data["prior_method"]:
                ids=["fixture deliberate miss"]
            return {"ids":ids,"method":"Проверить подпись, пределы изменений и кратности строк."}
        gateway.reply=reply
    mapping={"models.browser.example":gateway}
    if curriculum:
        denied=Fixture(KEY)
        denied.status=503
        mismatch=Fixture(KEY)
        mismatch.actual="unexpected-fixture-model"
        mismatch.reply=lambda value: {"ids":[]}
        mapping.update({"unavailable.browser.example":denied,"unknown.browser.example":mismatch})
    sys.argv=["academy","--data",folder,"--host","127.0.0.1","--port",str(port),"--require-auth"]
    with fixtures(mapping),patch.object(__main__,"Academy",
                side_effect=lambda path:core.Academy(path,clock=lambda:datetime(2026,12,1,12,tzinfo=timezone.utc))):
        __main__.main()


def verify():
    with tempfile.TemporaryDirectory() as folder:
        env=os.environ|{"ACADEMY_API_URL":"","ACADEMY_MODEL":"","ACADEMY_PROVIDERS":"{}",
                        "ACADEMY_SECRETS_DIR":str(Path(folder)/"secrets")}
        proc=subprocess.Popen([sys.executable,__file__,"--fixture",folder],stdout=subprocess.PIPE,text=True,env=env)
        try:
            url=proc.stdout.readline().strip().split()[-1]
            password=(Path(folder)/".panel-password").read_text().strip()
            with sync_playwright() as p:
                browser=p.chromium.launch(executable_path=shutil.which("chromium"),headless=True,args=["--no-sandbox"])
                page=browser.new_page(locale="ru",http_credentials={"username":"operator","password":password})
                page.goto(url)
                navigation=page.get_by_role("navigation",name="Основные разделы")
                page_errors=[]
                page.on("pageerror",lambda exception:page_errors.append(str(exception)))
                navigation.get_by_role("link",name="Модели и API",exact=True).click()
                page.get_by_role("button",name="Добавить поставщика").click()
                page.locator('#editor [name="preset"]').select_option("openai")
                page.locator('#editor [name="label"]').fill("Локальная фикстура Gateway")
                page.locator('#editor [name="url"]').fill("https://models.browser.example/v1")
                page.locator('#editor [name="api_key"]').fill(KEY)
                page.locator('#editor [name="billing"]').select_option("subscription")
                page.locator('#editor [name="terms"]').fill("Ручная проверка в локальной сети")
                for name in ("catalog_allowed","use_allowed","scope_academy","scope_orchestration"):
                    page.locator(f'#editor [name="{name}"]').check()
                page.get_by_role("button",name="Сохранить").click()
                page.get_by_role("button",name="Проверить подключение и получить каталог").click()
                model=page.locator("#pm-choices article").filter(has_text="fixture/chat-00")
                model.locator("input").check()
                page.get_by_role("button",name="Разрешить выбранные").click()
                expect(model.get_by_text("Допущена",exact=False)).to_be_visible()
                expect(page.locator("#pm-choices article")).to_have_count(25)
                expect(page.locator("#record .notice").get_by_text("Пропущено записей: 1",exact=False)).to_be_visible()
                assert KEY not in page.locator("#record").inner_text()
                model.get_by_role("button",name="Подготовить диагностику").click()
                page.get_by_role("button",name="Сохранить").click()
                expect(page.get_by_text("Подготовлено вызовов 2",exact=False)).to_be_visible()
                expect(page.get_by_role("button",name="Подтвердить диагностический вызов")).to_have_count(2)
                page.get_by_role("button",name="Подтвердить диагностический вызов").first.click()
                expect(page.get_by_role("button",name="Подтвердить диагностический вызов")).to_have_count(1)
                page.locator("#close").click()
                navigation.get_by_role("link",name="Рабочие пространства",exact=True).click()
                page.get_by_role("button",name="Создать поручение").click()
                page.locator('#editor [name="goal"]').fill("Проверить выбор исполнителя")
                page.locator('#editor [name="workflow"]').select_option("dynamic")
                page.locator('#editor [name="model"]').select_option("__auto")
                page.locator('#editor [name="explore"]').check()
                page.get_by_role("button",name="Сохранить").click()
                page.get_by_role("button",name="Открыть пространство").click()
                page.get_by_role("button",name="Просмотреть запрос").click()
                expect(page.get_by_text("operator_allowed_exploration",exact=False).first).to_be_visible()
                assert KEY not in page.locator("#record").inner_text()
                page.get_by_role("button",name="Разрешить показанный запрос").click()
                page.get_by_role("button",name="Отправить согласованный запрос").click()
                expect(page.get_by_role("button",name="Утвердить версию графа")).to_be_visible()
                page.locator("#close").click()
                navigation.get_by_role("link",name="Модели и API",exact=True).click()
                page.get_by_role("button",name="Управление поставщиком").click()
                page.get_by_role("button",name="Отключить поставщика").click()
                expect(page.get_by_role("button",name="Подключить поставщика")).to_be_visible()
                expect(page.locator("#pm-choices article")).to_have_count(25)
                assert not page_errors,page_errors
                browser.close()
        finally:
            proc.terminate()
            proc.wait(timeout=10)
    print("Chromium: подключение, каталог, лимиты, допуск, диагностика, автоматический выбор и отключение поставщика.")


if __name__=="__main__":
    parser=argparse.ArgumentParser()
    parser.add_argument("--fixture")
    args=parser.parse_args()
    server(args.fixture) if args.fixture else verify()
