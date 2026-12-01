"""Authenticated play-through of a complete document curriculum on a loopback gateway."""
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile

from playwright.sync_api import expect, sync_playwright

from manager_browser import KEY, server


def verify():
    with tempfile.TemporaryDirectory() as folder:
        environment = os.environ | {"ACADEMY_API_URL":"","ACADEMY_MODEL":"","ACADEMY_PROVIDERS":"{}",
                                    "ACADEMY_SECRETS_DIR":str(Path(folder)/"secrets")}
        process = subprocess.Popen([sys.executable,__file__,"--fixture",folder],stdout=subprocess.PIPE,text=True,env=environment)
        try:
            url=process.stdout.readline().strip().split()[-1]
            password=(Path(folder)/".panel-password").read_text().strip()
            with sync_playwright() as p:
                browser=p.chromium.launch(executable_path=shutil.which("chromium"),headless=True,args=["--no-sandbox"])
                page=browser.new_page(locale="ru",http_credentials={"username":"operator","password":password})
                page.on("dialog",lambda dialog:dialog.accept())
                errors=[]
                page.on("pageerror",lambda exception:errors.append(str(exception)))
                page.goto(url)
                nav=page.get_by_role("navigation",name="Основные разделы")
                nav.get_by_role("link",name="Модели и API",exact=True).click()
                page.get_by_role("button",name="Добавить поставщика").click()
                editor=page.locator("#editor")
                editor.locator('[name="preset"]').select_option("openai")
                editor.locator('[name="label"]').fill("Локальная учебная фикстура")
                editor.locator('[name="url"]').fill("https://models.browser.example/v1")
                editor.locator('[name="api_key"]').fill(KEY)
                editor.locator('[name="billing"]').select_option("subscription")
                editor.locator('[name="terms"]').fill("Разрешённый локальный стенд")
                editor.locator('[name="daily_tokens"]').fill("100000")
                for name in ("catalog_allowed","use_allowed","scope_academy"):
                    editor.locator(f'[name="{name}"]').check()
                editor.get_by_role("button",name="Сохранить").click()
                page.get_by_role("button",name="Проверить подключение и получить каталог").click()
                for n in range(4):
                    page.locator("#pm-choices article").filter(has_text=f"fixture/chat-{n:02}").locator("input").check()
                page.get_by_role("button",name="Разрешить выбранные").click()
                expect(page.locator("#pm-choices").get_by_text("Допущена",exact=False)).to_have_count(4)
                page.locator("#close").click()
                nav.get_by_role("link",name="Академия",exact=True).click()
                page.get_by_role("button",name="Создать программу").click()
                editor.locator('[name="goal"]').fill("Подготовить специалиста по проверке документов")
                editor.locator("summary").filter(has_text="Специалисты").click()
                editor.locator('[name="roles"][value="clerk"]').check()
                editor.locator('[name="research"]').check()
                editor.locator('[name="synthetic"]').check()
                editor.get_by_role("button",name="Сохранить").click()
                page.get_by_role("button",name="Начать обучение").click()
                expect(page.get_by_text("выполнено 0 из 8",exact=False)).to_be_visible()
                for stage in range(1,7):
                    page.get_by_role("button",name="Подготовить следующий запрос").click()
                    expect(page.get_by_text("Резерв до",exact=False)).to_be_visible()
                    page.get_by_role("button",name="Подтвердить следующий этап").click()
                    expect(page.get_by_text(f"выполнено {stage} из 8",exact=False)).to_be_visible()
                expect(page.get_by_text("до и после: Улучшение",exact=False)).to_be_visible()
                page.get_by_role("button",name="Утвердить опыт").click()
                expect(page.get_by_text("выполнено 7 из 8",exact=False)).to_be_visible()
                directory=page.evaluate("fetch('/api/control-center').then(r=>r.json())")
                plan=page.evaluate("id=>fetch('/api/control-center/'+id).then(r=>r.json())",directory["sessions"][0]["id"])
                source=plan["units"][0]["attempts"][0]["environment"]["model"]
                nav.get_by_role("link",name="Модели и API",exact=True).click()
                page.get_by_role("button",name="Управление поставщиком").click()
                page.locator("#pm-choices article").filter(has_text=source).locator("input").check()
                page.get_by_role("button",name="Запретить выбранные").click()
                expect(page.locator("#pm-choices").get_by_text("Допущена",exact=False)).to_have_count(3)
                page.locator("#close").click()
                nav.get_by_role("link",name="Академия",exact=True).click()
                page.get_by_role("button",name="Подготовить следующий запрос").click()
                page.get_by_role("button",name="Подтвердить следующий этап").click()
                expect(page.get_by_text("выполнено 8 из 8",exact=False)).to_be_visible()
                page.get_by_role("button",name="История специалиста").click()
                expect(page.locator("#record").get_by_text("Фикстура",exact=False)).to_be_visible()
                page.locator("#close").click()
                page.get_by_role("button",name="Аварийно остановить внешние вызовы").click()
                expect(page.get_by_text("Внешние вызовы остановлены.",exact=False)).to_be_visible()
                assert KEY not in page.locator("#app").inner_text()
                assert not errors,errors
                browser.close()
        finally:
            process.terminate()
            process.wait(timeout=10)
    print("Chromium: поставщик, каталог, учебная программа, экзамены, утверждение, перенос и остановка.")


if __name__=="__main__":
    if len(sys.argv)==3 and sys.argv[1]=="--fixture":
        server(sys.argv[2],curriculum=True)
    else:
        verify()
