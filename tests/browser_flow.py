"""Опциональная проверка панели. Запускать на отдельной пустой тестовой базе."""
import argparse
import shutil
from playwright.sync_api import sync_playwright, expect


def verify(url):
    with sync_playwright() as p:
        browser=p.chromium.launch(executable_path=shutil.which("chromium"),headless=True,args=["--no-sandbox"])
        page=browser.new_page(viewport={"width":1366,"height":900},locale="ru")
        errors=[]
        page.on("pageerror",lambda exc:errors.append(str(exc)))
        page.goto(url)
        navigation=page.get_by_role("navigation")
        def switch(label):
            navigation.get_by_role("link",name=label,exact=True).click()
        def submit(mode):
            page.locator("#mode").select_option(mode)
            page.locator("#session button").click()
            expect(page.locator("#detail")).to_be_visible()
            expect(page.locator("#record .state")).to_have_text("Сдано")
            page.locator("#close").click()
        expect(navigation.get_by_role("link")).to_have_count(10)
        expect(page.get_by_role("heading",name="AI Ферма")).to_be_visible()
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
        for width in (390,1366):
            page.set_viewport_size({"width":width,"height":844})
            for link in navigation.get_by_role("link").all():
                link.click()
                expect(page.locator("main h1")).to_be_visible()
                assert page.evaluate("document.documentElement.scrollWidth <= innerWidth + 1"),link.inner_text()
        assert not errors,errors
        browser.close()


if __name__=="__main__":
    parser=argparse.ArgumentParser()
    parser.add_argument("test_url",help="Адрес тестового экземпляра с пустой базой")
    verify(parser.parse_args().test_url)
    print("Проверен полный учебный цикл и 10 разделов в двух размерах окна.")
