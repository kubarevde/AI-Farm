"""Опциональная проверка панели. Запускать на отдельной пустой тестовой базе."""
import argparse
import shutil
from pathlib import Path
from io import BytesIO
from zipfile import ZipFile

from test_workspaces import fixture_parts
from test_bundle import FIELDS, fixture_document
from academy.workspace_formats import pack
import json
from playwright.sync_api import sync_playwright, expect


def verify(url, password=None):
    with sync_playwright() as p:
        browser=p.chromium.launch(executable_path=shutil.which("chromium"),headless=True,args=["--no-sandbox"])
        credentials={"username":"operator","password":password} if password else None
        page=browser.new_page(viewport={"width":1366,"height":900},locale="ru",http_credentials=credentials)
        errors=[]
        page.on("pageerror",lambda exc:errors.append(str(exc)))
        page.goto(url)
        navigation=page.get_by_role("navigation",name="Основные разделы")
        pages={"AI Academy":"center","Skills":"skills","Экзамены":"exams","База знаний":"knowledge",
               "Журнал событий":"journal","Настройки и ограничения":"settings","Саморазвитие":"selfdev",
               "Self-Development":"selfdev","Учебные программы":"programs","Модели и API":"models","Агенты":"agents",
               "Команды":"teams","Рабочие пространства":"workspaces","Управление обучением":"control"}
        def switch(label):
            page.evaluate("route=>{location.hash=route;}",pages[label])
        def submit(mode):
            page.locator("#mode").select_option(mode)
            page.locator("#session button").click()
            expect(page.locator("#detail")).to_be_visible()
            expect(page.locator("#record .state")).to_have_text("Сдано")
            page.locator("#close").click()
        expect(navigation.get_by_role("link")).to_have_count(9)
        expect(page.get_by_role("heading",name="Обзор")).to_be_visible()
        switch("AI Academy")
        submit("baseline")
        submit("practice")
        submit("exam")
        switch("Skills")
        page.get_by_role("button",name="Активировать эту версию").first.click()
        expect(page.locator("#app .state").first).to_have_text("Активен")
        switch("Экзамены")
        page.get_by_role("button",name="Открыть повторный замер").first.click()
        page.locator("#session button").click()
        expect(page.locator("#record .state")).to_have_text("Сдано")
        page.locator("#close").click()
        switch("Экзамены")
        expect(page.get_by_text("Качество на этой паре не изменилось.").first).to_be_visible()
        switch("База знаний")
        page.get_by_role("button",name="Предложить запись").click()
        page.locator("[name=body]").fill("Сверять порядок после отбора.")
        page.locator("[name=origin]").fill("Тестовый протокол панели.")
        page.get_by_role("button",name="Сохранить").click()
        page.get_by_role("button",name="Проверить запись").first.click()
        page.locator("[name=evidence]").fill("Сверено оператором.")
        page.get_by_role("button",name="Сохранить").click()
        expect(page.locator("#app .state").first).to_have_text("Проверено")
        switch("Учебные программы")
        page.get_by_role("button",name="Изменить программу").first.click()
        page.locator("#editor [name=level]").select_option("2")
        page.get_by_role("button",name="Сохранить").click()
        expect(page.locator("#editor")).not_to_be_visible()
        switch("Настройки и ограничения")
        page.get_by_role("button",name="Остановить все запуски").click()
        expect(page.get_by_role("button",name="Возобновить запуски")).to_be_visible()
        page.get_by_role("button",name="Возобновить запуски").click()
        expect(page.get_by_role("button",name="Остановить все запуски")).to_be_visible()
        switch("Агенты")
        page.get_by_role("button",name="Профиль и диагностика").first.click()
        expect(page.get_by_role("heading",name="Карта компетенций")).to_be_visible()
        page.get_by_role("button",name="Открыть рекомендованное занятие").click()
        expect(page.locator("#session")).to_be_visible()
        page.locator("#module").select_option("file")
        page.locator("#mode").select_option("practice")
        page.locator("#session button").click()
        file_link=page.get_by_role("link",name="Скачать queue.csv")
        expect(file_link).to_be_visible()
        with page.expect_download() as csv:
            file_link.click()
        assert "archived" in csv.value.path().read_text()
        page.locator("#close").click()
        submit("exam")
        switch("Skills")
        page.get_by_role("button",name="Активировать эту версию").first.click()
        expect(page.locator("#app .state").first).to_have_text("Активен")
        switch("Экзамены")
        page.get_by_role("button",name="Создать серию").click()
        page.locator("#editor [name=design]").select_option("transfer")
        page.get_by_role("button",name="Сохранить").click()
        expect(page.locator("#editor")).not_to_be_visible()
        for i in range(12):
            page.locator('[data-op="trial"]').first.click()
            expect(page.get_by_text(f"выполнено {i+1}/12",exact=False)).to_be_visible()
        expect(page.get_by_text("Минимально достаточный профиль · недостаточно применимых измерений")).to_be_visible()
        switch("База знаний")
        page.get_by_role("button",name="Права на пример").first.click()
        page.locator('#editor [value="lora"]').check()
        page.locator('#editor [name="basis"]').fill("Проверены права на синтетический пример.")
        page.get_by_role("button",name="Сохранить").click()
        expect(page.locator("#editor")).not_to_be_visible()
        with page.expect_download() as datafile:
            page.get_by_role("link",name="JSONL · lora",exact=True).click()
        import json
        example=json.loads(datafile.value.path().read_text())
        assert example["permission"]["uses"]==["lora"]
        switch("Self-Development")
        page.get_by_role("button",name="Создать учебный эксперимент").click()
        page.get_by_role("button",name="Подготовить патч").click()
        page.get_by_role("button",name="Сохранить").click()
        page.get_by_role("button",name="Проверить в песочнице").click()
        expect(page.get_by_text("Ожидает решения",exact=True)).to_be_visible()
        page.get_by_role("button",name="Решение оператора").click()
        page.locator('#editor [name="verdict"]').select_option("approved")
        page.locator('#editor [name="note"]').fill("Контрольная серия воспроизведена.")
        page.get_by_role("button",name="Сохранить").click()
        expect(page.get_by_text("Утверждено",exact=True)).to_be_visible()
        page.get_by_role("button",name="Открыть отчёт").click()
        expect(page.get_by_text("Независимый отчёт",exact=True)).to_be_visible()
        expect(page.locator("#record")).to_contain_text('"passed": 54')
        page.locator("#close").click()
        switch("Команды")
        page.get_by_role("button",name="Создать команду").click()
        page.locator('#editor [name="goal"]').fill("Проверка команды в браузере")
        page.get_by_role("button",name="Сохранить").click()
        page.get_by_role("button",name="Открыть команду").click()
        expect(page.get_by_text("Проверка команды в браузере",exact=True)).to_be_visible()
        page.get_by_role("button",name="Выполнить этап").click()
        final=page.get_by_role("listitem").filter(has=page.get_by_text("Независимая проверка итогового ответа",exact=True))
        final.get_by_role("button",name="Выполнить этап").click()
        page.get_by_role("button",name="Решение оператора").click()
        page.locator('#editor [name="note"]').fill("Рубрика приняла закрытое задание.")
        page.get_by_role("button",name="Сохранить").click()
        page.get_by_role("button",name="Открыть команду").click()
        expect(page.get_by_text("Проверенная запись памяти",exact=False)).to_be_visible()
        page.locator("#close").click()
        switch("Рабочие пространства")
        page.get_by_role("button",name="Создать поручение").click()
        page.locator('#editor [name="goal"]').fill("Заменить «Оценка: 7» на «Оценка: 8»")
        page.locator('#editor [name="model"]').select_option("simulator")
        page.get_by_role("button",name="Сохранить").click()
        page.get_by_role("button",name="Открыть пространство").click()
        page.get_by_role("button",name="Загрузить исходники").click()
        doc=BytesIO()
        with ZipFile(doc,"w") as archive:
            for name,data in fixture_parts().items():
                archive.writestr(name,data)
        page.locator('#editor input[type=file]').set_input_files({
            "name":"report.docx","mimeType":"application/vnd.openxmlformats-officedocument.wordprocessingml.document","buffer":doc.getvalue()})
        page.get_by_role("button",name="Сохранить").click()
        page.get_by_role("button",name="Запросить план у simulator").click()
        page.get_by_role("button",name="Подтвердить план").click()
        for stage in ("Проанализировать исходники","Применить зарегистрированный инструмент",
                      "Независимо проверить результат","Подготовить ZIP и отчёт"):
            item=page.get_by_role("listitem").filter(has=page.get_by_text(stage,exact=True))
            item.get_by_role("button",name="Выполнить этап").click()
        expect(page.locator("#record ins")).to_have_text("Оценка: 8")
        with page.expect_download() as downloaded:
            page.get_by_role("link",name="workspace.zip").click()
        with ZipFile(downloaded.value.path()) as archive:
            assert set(archive.namelist())=={"results/result.docx","verification.json"}
        page.locator("#close").click()
        page.get_by_role("button",name="Создать поручение").click()
        page.locator('#editor [name="goal"]').fill("Сверить контрольный комплект")
        page.locator('#editor [name="workflow"]').select_option("bundle")
        page.get_by_role("button",name="Сохранить").click()
        bundle_card=page.get_by_text("Сверить контрольный комплект",exact=False).locator("..")
        bundle_card.get_by_role("button",name="Открыть пространство").click()
        page.get_by_role("button",name="Загрузить исходники").click()
        data=pack({f"card-{index:02}.docx":fixture_document(index) for index in (0,5,6)})
        page.locator('#editor input[type=file]').set_input_files({
            "name":"control.zip","mimeType":"application/zip","buffer":data})
        page.get_by_role("button",name="Сохранить").click()
        page.get_by_role("button",name="Настроить схему комплекта").click()
        page.locator('#editor [name="config"]').fill(json.dumps({"fields":FIELDS,
            "authority":["card-00.docx"],"missing_marker":"[УТОЧНИТЬ]"},ensure_ascii=False))
        page.get_by_role("button",name="Сохранить").click()
        def bundle_step(label):
            item=page.get_by_role("listitem").filter(has=page.get_by_text(label,exact=True))
            button=item.get_by_role("button",name="Выполнить этап")
            button.click()
            expect(button).to_have_count(0)
        for phase in ("Безопасно распаковать ZIP","Составить реестр","Индексировать документы",
                      "Извлечь сведения","Сверить и предложить правки"):
            bundle_step(phase)
        page.get_by_role("button",name="Расхождения и правки").click()
        expect(page.locator("#workspace-result del").first).to_be_visible()
        page.get_by_role("button",name="Утвердить показанные правки").click()
        for phase in ("Внести адресные правки DOCX","Независимо проверить комплект"):
            bundle_step(phase)
        page.get_by_role("button",name="Зафиксировать профессиональное решение").click()
        page.locator('#editor [name="verdict"]').select_option("release_with_notes")
        page.locator('#editor [name="note"]').fill("Открытое поле отмечено в отчёте.")
        page.get_by_role("button",name="Сохранить").click()
        bundle_step("Проверить и собрать ZIP")
        with page.expect_download() as downloaded_bundle:
            page.get_by_role("link",name="workspace.zip").click()
        with ZipFile(downloaded_bundle.value.path()) as archive:
            assert {"documents/card-05.docx","verification.json"}<=set(archive.namelist())
        page.locator("#close").click()
        page.get_by_role("button",name="Создать поручение").click()
        page.locator('#editor [name="goal"]').fill("Контроль динамического графа")
        page.locator('#editor [name="workflow"]').select_option("dynamic")
        page.locator('#editor [name="model"]').select_option("simulator")
        page.get_by_role("button",name="Сохранить").click()
        card=page.get_by_text("Контроль динамического графа",exact=False).locator("..")
        card.get_by_role("button",name="Открыть пространство").click()
        for stage in range(2):
            page.get_by_role("button",name="Просмотреть запрос").click()
            expect(page.get_by_role("heading",name="Точный запрос")).to_be_visible()
            page.get_by_role("button",name="Разрешить показанный запрос").click()
            page.get_by_role("button",name="Отправить согласованный запрос").click()
            if stage==0:
                page.get_by_role("button",name="Утвердить версию графа").click()
                bundle_step("brief")
        bundle_step("Контроль динамического графа")
        bundle_step("collect")
        expect(page.locator("#record")).to_contain_text("Готово")
        page.locator("#close").click()
        for width in (390,1366):
            page.set_viewport_size({"width":width,"height":844})
            for route in ["home","orchestrator","control","agents","workspaces","knowledge","models","selfdev","approvals",*pages.values()]:
                page.evaluate("route=>{location.hash=route;}",route)
                expect(page.locator("main h1")).to_be_visible()
                assert page.evaluate("document.documentElement.scrollWidth <= innerWidth + 1"),route
        assert not errors,errors
        browser.close()


if __name__=="__main__":
    parser=argparse.ArgumentParser()
    parser.add_argument("test_url",help="Адрес тестового экземпляра с пустой базой")
    parser.add_argument("--password-file",type=Path,help="Приватный файл оператора тестового экземпляра")
    args=parser.parse_args()
    verify(args.test_url,args.password_file.read_text().strip() if args.password_file else None)
    print("Проверены прежние операции и девять основных разделов.")
