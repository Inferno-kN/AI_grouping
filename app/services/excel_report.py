from openpyxl import Workbook
from io import BytesIO


def build_grouping_workbook(response):
    wb = Workbook()
    ws = wb.active
    ws.title = 'Группировка'
    ws.append(['Группа', "Фраза", "Частотность", "Источник", "Ошибка"])
    for group in response.groups:
        for phrase in group.phrases:
            ws.append([group.name, phrase.text, phrase.frequency, response.source, response.error or ""])
    for phrase in response.ungrouped:
        ws.append(["Без группы", phrase.text, phrase.frequency, response.source, response.error or ""])

    output = BytesIO()
    wb.save(output)
    output.seek(0)
    return output
