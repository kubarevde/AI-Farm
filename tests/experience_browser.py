"""Offline onboarding, workflow, responsive layout and reproducible browser measurements."""
import argparse
import json
import os
from pathlib import Path
import shutil
import statistics
import subprocess
import sys
import tempfile
from urllib.parse import urlparse
from zipfile import ZipFile

from playwright.sync_api import expect, sync_playwright
from manager_browser import KEY, server
from test_bundle import FIELDS, fixture_document, pack

GOAL="Сверить комплект документов отдела закупок"


def start(folder, port=0):
    env=os.environ|{"ACADEMY_PROVIDERS":"{}","ACADEMY_API_URL":"","ACADEMY_MODEL":"",
                    "ACADEMY_SECRETS_DIR":str(Path(folder)/"secrets")}
    proc=subprocess.Popen([sys.executable,__file__,"--fixture",folder,str(port)],stdout=subprocess.PIPE,text=True,env=env)
    return proc,proc.stdout.readline().strip().split()[-1]


def verify(screens, axe):
    with tempfile.TemporaryDirectory() as folder, sync_playwright() as p:
        process,url=start(folder)
        browser=p.chromium.launch(executable_path=shutil.which("chromium"),headless=True,args=["--no-sandbox"])
        password=(Path(folder)/".panel-password").read_text().strip()
        page=browser.new_page(locale="ru",viewport={"width":1366,"height":768},color_scheme="light",
                             http_credentials={"username":"operator","password":password})
        page.set_default_timeout(10000)
        page.on("dialog",lambda d:d.accept())
        errors=[]
        page.on("pageerror",lambda e:errors.append(str(e)))
        write_requests=[]
        page.on("request",lambda r:write_requests.append(r.url) if r.method=="POST" else None)
        editor=page.locator("#editor")
        nav=page.get_by_role("navigation",name="Основные разделы")
        waits={}

        def button(name):
            return page.get_by_role("button",name=name,exact=True)

        def go(route):
            page.goto(url+"/#"+route)
            expect(page.locator("#app")).to_have_attribute("aria-busy","false")

        def shot(name):
            if screens:
                screens.mkdir(parents=True,exist_ok=True)
                page.screenshot(path=screens/(name+".jpg"),quality=86,animations="disabled",full_page=False)

        def audit(name):
            if not axe:
                return
            page.evaluate(axe.read_text())
            results=page.evaluate("""async()=>await axe.run({runOnly:{type:'tag',values:['wcag2a','wcag2aa','wcag21a','wcag21aa']}})""")
            waits[name]=[{ "id":x["id"],"targets":[n["target"] for n in x["nodes"]]} for x in results["violations"]]

        def settings(label,host,metered=False):
            button("Добавить поставщика").click()
            editor.locator('[name="preset"]').select_option("openai")
            editor.locator('[name="label"]').fill(label)
            editor.locator('[name="url"]').fill("https://"+host+"/v1")
            editor.locator('[name="api_key"]').fill(KEY)
            editor.locator('[name="billing"]').select_option("token" if metered else "subscription")
            editor.locator('[name="terms"]').fill("Разрешённая локальная фикстура")
            editor.locator('[name="daily_tokens"]').fill("100000")
            for name in ("catalog_allowed","use_allowed","scope_academy"):
                editor.locator(f'[name="{name}"]').check()
            if metered:
                for name in ("daily_usd_micro","monthly_usd_micro"):
                    editor.locator(f'[name="{name}"]').fill("1")
            button("Сохранить").click()
            expect(page.locator("#detail-title")).to_have_text(label)

        def step(phase):
            item=page.get_by_role("listitem").filter(has=page.get_by_text(phase,exact=True))
            action=item.get_by_role("button",name="Выполнить этап")
            action.click()
            expect(action).to_have_count(0)

        try:
            go("home")
            expect(nav.get_by_role("link")).to_have_count(9)
            expect(page.get_by_text("Пока нет активных поручений.",exact=False)).to_be_visible()
            assert not write_requests
            audit("overview_light")
            shot("overview-light")
            page.get_by_role("link",name="Начать настройку").click()
            button("Далее").click()
            settings("Контрольный шлюз","models.browser.example")
            assert KEY not in page.locator("#record").inner_text()
            button("Закрыть карточку").click()
            button("Далее").click()
            button("Управление поставщиком").click()
            button("Проверить подключение и получить каталог").click()
            expect(page.locator("#pm-choices article")).to_have_count(25)
            page.get_by_label("Поиск по ID модели").fill("chat-01")
            expect(page.locator("#pm-choices article:visible")).to_have_count(1)
            page.get_by_label("Поиск по ID модели").clear()
            for n in range(4):
                page.locator("#pm-choices article").filter(has_text=f"fixture/chat-{n:02}").locator("input").check()
            button("Разрешить выбранные").click()
            expect(page.locator("#pm-choices").get_by_text("Допущена",exact=False)).to_have_count(4)
            shot("model-catalog")
            button("Закрыть карточку").click()
            button("Далее").click()
            expect(page.get_by_text("Разрешено моделей: 4.",exact=False)).to_be_visible()
            button("Далее").click()
            button("Управление поставщиком").click()
            page.locator("#pm-choices article").filter(has_text="fixture/chat-00").get_by_role("button",name="Подготовить диагностику").click()
            button("Сохранить").click()
            expect(page.get_by_text("Подготовлено вызовов 2",exact=False)).to_be_visible()
            assert len(page.get_by_role("button",name="Подтвердить диагностический вызов").all())==2
            button("Закрыть карточку").click()
            button("Далее").click()
            page.locator("#setup-role").select_option("clerk")
            button("Далее").click()
            port=urlparse(url).port
            process.terminate()
            process.wait(10)
            process,url=start(folder,port)
            page.reload()
            expect(page.get_by_role("heading",name="Первая учебная программа")).to_be_visible()
            button("Предложить учебный план").click()
            expect(editor.locator('[name="direction"]')).to_have_value("documents")
            editor.locator('[name="research"]').check()
            editor.locator('[name="synthetic"]').check()
            button("Сохранить").click()
            button("Открыть созданную программу").click()
            button("Начать обучение").click()
            for stage in range(1,7):
                button("Подготовить следующий запрос").click()
                expect(page.get_by_text("SHA-256",exact=False)).to_be_visible()
                button("Подтвердить следующий этап").click()
                expect(page.get_by_text(f"выполнено {stage} из 8",exact=False)).to_be_visible()
            button("Утвердить опыт").click()
            expect(page.get_by_text("выполнено 7 из 8",exact=False)).to_be_visible()
            button("Подготовить следующий запрос").click()
            button("Подтвердить следующий этап").click()
            expect(page.get_by_text("выполнено 8 из 8",exact=False)).to_be_visible()
            button("Переключить тему").click()
            expect(page.locator("html")).to_have_attribute("data-theme","dark")
            audit("academy_dark")
            shot("academy-dark")
            go("orchestrator")
            page.get_by_label("Что нужно сделать?").fill(GOAL)
            button("Подготовить поручение").click()
            expect(page.get_by_role("status").filter(has_text="Выберите поддерживаемый сценарий")).to_be_visible()
            page.get_by_label("Сценарий").select_option("documents")
            page.locator('#orchestrator-form [name="project"]').fill("Отдел закупок")
            shot("orchestrator-dark")
            button("Подготовить поручение").click()
            expect(editor.locator('[name="workflow"]')).to_have_value("bundle")
            button("Сохранить").click()
            button("Загрузить исходники").click()
            files=pack({f"card-{index:02}.docx":fixture_document(index) for index in (0,5,6)})
            editor.locator("input[type=file]").set_input_files({"name":"control.zip","mimeType":"application/zip","buffer":files})
            button("Сохранить").click()
            button("Настроить схему комплекта").click()
            editor.locator('[name="config"]').fill(json.dumps({"fields":FIELDS,"authority":["card-00.docx"],
                                                              "missing_marker":"[УТОЧНИТЬ]"},ensure_ascii=False))
            button("Сохранить").click()
            for phase in ("Безопасно распаковать ZIP","Составить реестр","Индексировать документы",
                          "Извлечь сведения","Сверить и предложить правки"):
                step(phase)
            button("Расхождения и правки").click()
            expect(page.locator("#workspace-result del").first).to_be_visible()
            shot("document-review")
            button("Утвердить показанные правки").click()
            for phase in ("Внести адресные правки DOCX","Независимо проверить комплект"):
                step(phase)
            button("Зафиксировать профессиональное решение").click()
            editor.locator('[name="verdict"]').select_option("release_with_notes")
            editor.locator('[name="note"]').fill("Открытое поле зафиксировано.")
            button("Сохранить").click()
            step("Проверить и собрать ZIP")
            with page.expect_download() as downloaded:
                page.get_by_role("link",name="workspace.zip").click()
            with ZipFile(downloaded.value.path()) as archive:
                assert "verification.json" in archive.namelist()
            button("Закрыть карточку").click()
            go("resources")
            expect(page.get_by_text("7 вызовов",exact=False).first).to_be_visible()
            page.get_by_label("Группировка за месяц").select_option("sessions")
            expect(page.get_by_role("table")).to_contain_text("Документовед")
            shot("resources-dark")
            go("models")
            settings("Недоступная фикстура","unavailable.browser.example")
            button("Проверить подключение и получить каталог").click()
            expect(page.locator("#record")).to_contain_text("Временная недоступность")
            button("Добавить модель вручную").click()
            long_id="fixture/"+"very-long-model-name-"*8+"revision"
            editor.locator('[name="external"]').fill(long_id)
            editor.locator('[name="kind"]').select_option("text")
            button("Сохранить").click()
            page.get_by_label("Поиск по ID модели").fill("very-long-model")
            expect(page.locator("#pm-choices article:visible label")).to_contain_text(long_id)
            page.set_viewport_size({"width":390,"height":844})
            assert page.evaluate("document.querySelector('#pm-choices').scrollWidth <= document.querySelector('#pm-choices').clientWidth+1")
            page.set_viewport_size({"width":1366,"height":768})
            button("Закрыть карточку").click()
            settings("Фикстура с малым бюджетом","unknown.browser.example",metered=True)
            button("Проверить подключение и получить каталог").click()
            model=page.locator("#pm-choices article").filter(has_text="fixture/chat-00")
            model.get_by_role("button",name="Настроить модель").click()
            editor.locator('[name="input_usd_micro_per_million"]').fill("1000000")
            editor.locator('[name="output_usd_micro_per_million"]').fill("1000000")
            button("Сохранить").click()
            model.locator("input").check()
            button("Разрешить выбранные").click()
            model.get_by_role("button",name="Подготовить диагностику").click()
            button("Сохранить").click()
            page.get_by_role("button",name="Подтвердить диагностический вызов").first.click()
            expect(page.locator("#record")).to_contain_text("бюджет")
            button("Закрыть карточку").click()
            page.locator("article").filter(has_text="Фикстура с малым бюджетом").get_by_role("button",name="Управление поставщиком").click()
            button("Настроить ограничения и ключ").click()
            for name in ("daily_usd_micro","monthly_usd_micro"):
                editor.locator(f'[name="{name}"]').fill("100000")
            button("Сохранить").click()
            model.get_by_role("button",name="Подготовить диагностику").click()
            button("Сохранить").click()
            page.get_by_role("button",name="Подтвердить диагностический вызов").first.click()
            expect(page.locator("#record")).to_contain_text("error")
            button("Закрыть карточку").click()
            go("approvals")
            expect(page.get_by_text("Сверьте исход и списание",exact=False)).to_be_visible()
            go("resources")
            expect(page.get_by_text("Вызовы с неизвестным исходом: 1",exact=True).first).to_be_visible()
            go("setup")
            button("8. Центр управления").click()
            button("Открыть обзор").click()
            expect(page.get_by_role("heading",name="Обзор",exact=True)).to_be_visible()
            button("Остановить внешние вызовы").click()
            expect(button("Внешние вызовы остановлены")).to_be_visible()
            no_posts=len(write_requests)
            for width,height in ((1920,1080),(1366,768),(390,844)):
                page.set_viewport_size({"width":width,"height":height})
                for route in ("home","orchestrator","control","agents","workspaces","knowledge","models","selfdev","approvals","resources"):
                    go(route)
                    expect(page.locator("main h1")).to_be_visible()
                    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth+1"),(width,route)
            assert len(write_requests)==no_posts
            go("home")
            page.reload()
            expect(page.locator("#app")).to_have_attribute("aria-busy","false")
            page.keyboard.press("Tab")
            expect(page.get_by_role("link",name="К содержанию")).to_be_focused()
            page.keyboard.press("Enter")
            expect(page.locator("main")).to_be_focused()
            button("Меню").focus()
            page.keyboard.press("Enter")
            expect(nav.get_by_role("link",name="Обзор")).to_be_focused()
            page.keyboard.press("Escape")
            expect(button("Меню")).to_be_focused()
            shot("mobile")
            audit("mobile_dark")
            timings=[]
            for _ in range(5):
                page.reload()
                expect(page.locator("#app")).to_have_attribute("aria-busy","false")
                page.wait_for_function("performance.getEntriesByName(location.origin+'/api/operator/approvals').length")
                timings.append(page.evaluate("""()=>{const entries=performance.getEntriesByType('resource');return {
                    ready_ms: Math.max(...entries.filter(e=>e.name.includes('/api/')).map(e=>e.responseEnd)),
                    bytes: entries.reduce((n,e)=>n+e.encodedBodySize,0)+performance.getEntriesByType('navigation')[0].encodedBodySize,
                    count: entries.length};}"""))
            assert not errors,errors
            print(json.dumps({"chromium":browser.version,"median":{k:round(statistics.median(t[k] for t in timings),2)
                  for k in timings[0]},"samples":timings,"axe":waits},ensure_ascii=False))
            assert not any(waits.values()),waits
        finally:
            process.terminate()
            process.wait(10)
            browser.close()


if __name__=="__main__":
    if len(sys.argv)>1 and sys.argv[1]=="--fixture":
        server(sys.argv[2],curriculum=True,port=int(sys.argv[3]))
    else:
        parser=argparse.ArgumentParser()
        parser.add_argument("--screens",type=Path)
        parser.add_argument("--axe",type=Path)
        args=parser.parse_args()
        verify(args.screens,args.axe)
