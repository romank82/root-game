"""Privacy-preserving campaign reporting. All period bounds are half-open UTC."""
from datetime import datetime, timezone
from io import BytesIO
from textwrap import wrap
from xml.sax.saxutils import escape

from sqlalchemy import case, distinct, func, select

from app.rewarded_ads_models import AdSession


def utc(value):
    return value.replace(tzinfo=timezone.utc) if value.tzinfo is None else value.astimezone(timezone.utc)


def aggregate(db, campaign, start, end, now):
    if start >= end:
        raise ValueError('Invalid period')
    groups = {kind: {} for kind in ('day', 'country', 'placement')}
    stats = {}
    for key, column in [('impressions', AdSession.impression_at), ('completed', AdSession.completed_at), ('clicks', AdSession.clicked_at)]:
        cond = (AdSession.campaign_id == campaign.id, column >= start, column < end)
        num, unique, paid, reward = db.execute(select(
            func.count(), func.count(distinct(AdSession.player_id)),
            func.sum(case((AdSession.reward_nano > 0, 1), else_=0)),
            func.sum(AdSession.reward_nano),
        ).where(*cond)).one()
        stats[key] = num
        if key == 'impressions':
            stats['unique_viewers'] = unique
        if key == 'completed':
            stats.update(paid_completed=paid or 0, period_spent_nano=str(reward or 0))
        day = func.date(func.timezone('UTC', column)) if db.get_bind().dialect.name == 'postgresql' else func.date(column)
        for kind, dim in [('day', day), ('country', AdSession.country), ('placement', AdSession.placement)]:
            for label, count in db.execute(select(dim, func.count()).where(*cond).group_by(dim)):
                item = groups[kind].setdefault(str(label) if label is not None else 'unknown', {})
                item[key] = count
    # Cohort rate cannot exceed 100% if completions cross the period boundary.
    cohort_completed = db.scalar(select(func.count()).where(
        AdSession.campaign_id == campaign.id, AdSession.impression_at >= start,
        AdSession.impression_at < end, AdSession.completed_at < min(now, end))) or 0
    reserved = db.scalar(select(func.sum(AdSession.reward_nano)).where(
        AdSession.campaign_id == campaign.id, AdSession.status == 'reserved', AdSession.expires_at > now)) or 0
    return dict(stats, campaign_id=campaign.id, title=campaign.name,
                start=utc(start).isoformat(), end=utc(end).isoformat(), timezone='UTC',
                generated_at=utc(now).isoformat(), spent_nano=str(campaign.spent_nano),
                budget_nano=str(campaign.budget_nano), reserved_nano=str(reserved),
                remaining_nano=str(campaign.budget_nano - campaign.spent_nano - reserved),
                completion_rate=round(cohort_completed / stats['impressions'], 4) if stats['impressions'] else 0,
                **{f'by_{kind}': [dict(label=label, **{k: values.get(k, 0) for k in ('impressions', 'completed', 'clicks')})
                                    for label, values in sorted(items.items())] for kind, items in groups.items()})


LABELS = {
    'campaign_id': 'Campaign ID', 'title': 'Campaign', 'start': 'From (inclusive)', 'end': 'Until (exclusive)',
    'timezone': 'Timezone', 'generated_at': 'Generated', 'impressions': 'Impressions',
    'unique_viewers': 'Unique viewers', 'completed': 'Completed', 'completion_rate': 'Same-period cohort completion rate',
    'clicks': 'Clicks', 'paid_completed': 'Paid completions', 'period_spent_nano': 'Period rewards (nanoROOT)',
    'spent_nano': 'Campaign rewards to date (nanoROOT)', 'budget_nano': 'Campaign budget (nanoROOT)',
    'reserved_nano': 'Active reservations (nanoROOT)', 'remaining_nano': 'Available now (nanoROOT)',
}
NOTE = 'Counts use the event time in UTC. Completion rate counts impressions completed in the same period. Campaign budget, spend and availability are current snapshots. No player-level data.'
MIME = {'xlsx': 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet', 'pdf': 'application/pdf'}


def render_report(report, fmt):
    if fmt not in MIME:
        raise ValueError('Unknown export format')
    buffer = BytesIO()
    if fmt == 'xlsx':
        from openpyxl import Workbook
        from openpyxl.styles import Font, PatternFill
        from openpyxl.cell.cell import ILLEGAL_CHARACTERS_RE

        book = Workbook()
        summary = book.active
        summary.title = 'Summary'

        def sheet(ws, rows, width):
            for row in rows:
                ws.append([ILLEGAL_CHARACTERS_RE.sub('', val) if isinstance(val, str) else val for val in row])
                for cell, value in zip(ws[ws.max_row], row):
                    if isinstance(value, str):
                        cell.data_type = 's'  # Never permit campaign text to become a formula.
            for cell in ws[1]:
                cell.font = Font(color='FFFFFF', bold=True)
                cell.fill = PatternFill('solid', fgColor='173B31')
            ws.freeze_panes = 'A2'
            ws.column_dimensions['A'].width = width
            ws.column_dimensions['B'].width = 42
            ws.column_dimensions['C'].width = 14
            ws.column_dimensions['D'].width = 14

        sheet(summary, [('CHIMERA / Ad report', 'Value'), *[(name, report[key]) for key, name in LABELS.items()],
                        ('Methodology', NOTE)], 45)
        for kind in ('day', 'country', 'placement'):
            rows = [(r['label'], r['impressions'], r['completed'], r['clicks']) for r in report[f'by_{kind}']]
            sheet(book.create_sheet(f'By {kind}'), [(kind.title(), 'Impressions', 'Completed', 'Clicks'), *rows], 22)
        book.save(buffer)
    else:
        from reportlab.lib import colors
        from reportlab.lib.styles import getSampleStyleSheet
        from reportlab.pdfbase import pdfmetrics
        from reportlab.pdfbase.cidfonts import UnicodeCIDFont
        from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

        # Browser-independent CID font renders Russian/English/Chinese campaign titles.
        name = 'STSong-Light'
        if name not in pdfmetrics.getRegisteredFontNames():
            pdfmetrics.registerFont(UnicodeCIDFont(name))
        styles = getSampleStyleSheet()
        styles['Normal'].fontName = name
        styles['Normal'].wordWrap = 'CJK'
        styles['Title'].textColor = colors.HexColor('#173B31')

        def pdf_cell(value):
            return Paragraph(escape(str(value)) if value is not None else ' ', styles['Normal'])

        rows = [[pdf_cell(key), pdf_cell(report[field])] for field, key in LABELS.items()]
        table = Table(rows, colWidths=(190, 290), hAlign='LEFT')
        table.setStyle(TableStyle([('ROWBACKGROUNDS', (0, 0), (-1, -1), [colors.HexColor('#EDF4F0'), colors.white]),
                                   ('VALIGN', (0, 0), (-1, -1), 'TOP'), ('BOTTOMPADDING', (0, 0), (-1, -1), 6)]))
        story = [Paragraph('CHIMERA / Advertising report', styles['Title']), Spacer(1, 18), table, Spacer(1, 16)]
        for kind in ('day', 'country', 'placement'):
            story.append(Paragraph(f'By {kind}', styles['Heading2']))
            header = [pdf_cell('Value'), pdf_cell('Impressions'), pdf_cell('Completed'), pdf_cell('Clicks')]
            breakdown = [[pdf_cell(row['label']), pdf_cell(row['impressions']), pdf_cell(row['completed']), pdf_cell(row['clicks'])]
                         for row in report[f'by_{kind}']]
            breakdown_table = Table([header, *breakdown] if breakdown else [header], colWidths=(190, 90, 90, 90), hAlign='LEFT', repeatRows=1)
            breakdown_table.setStyle(TableStyle([
                ('ROWBACKGROUNDS', (0, 1), (-1, -1), [colors.HexColor('#EDF4F0'), colors.white]),
                ('VALIGN', (0, 0), (-1, -1), 'TOP'),
                ('BOTTOMPADDING', (0, 0), (-1, -1), 6),
            ]))
            story.extend([breakdown_table, Spacer(1, 14)])
        story.extend([Spacer(1, 2), Paragraph(' '.join(wrap(NOTE)), styles['Normal'])])
        doc = SimpleDocTemplate(buffer, title='CHIMERA - Advertising report', author='CHIMERA')
        doc.build(story)
    return buffer.getvalue()
