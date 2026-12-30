from pathlib import Path
from types import SimpleNamespace
import io
import json

import httpx
import pikepdf
import pytest
import yaml

from impots_pro import cli,downloader
from impots_pro.config import load_config
from paperless_import_common.archive import DocumentArchive
from paperless_import_common import source_import
from paperless_import_common.paperless import PaperlessClient


def config_file(tmp_path):
    path=tmp_path/'config.yaml'
    path.write_text(yaml.safe_dump({'paperless':{'url':'https://paperless.example'},
        'browser':{'profile':'shared-profile'},'impots_pro':{'download_dir':'pro-docs'},
        'import':{'impots_pro':{'rules':[]}}}))
    return path


def test_pro_uses_common_browser_paths_and_separate_manifest_rules_and_report(tmp_path):
    c=load_config(config_file(tmp_path))
    assert c.pro.browser.profile==tmp_path/'shared-profile'
    assert c.common.manifest_path==tmp_path/'pro-docs/manifest.json'
    assert c.common.report_path==tmp_path/'.state/reports/impots_pro.json'
    assert c.common.import_.rules==()


@pytest.mark.parametrize('url',['http://cfspro.impots.gouv.fr','https://evil.example/','https://user:secret@cfspro.impots.gouv.fr/'])
def test_pro_rejects_nonofficial_or_credential_urls(tmp_path,url):
    path=config_file(tmp_path);data=yaml.safe_load(path.read_text());data['impots_pro']['login_url']=url
    path.write_text(yaml.safe_dump(data))
    with pytest.raises(ValueError,match='HTTPS'):
        load_config(path)


def cfe_links(url='https://cfspro.impots.gouv.fr/adelie2mapi/xhtml/impots/cfe/avis_cfe.xhtml'):
    return [{'column':7,'number':0,'href':url,'text':'Rôle général','pdf':False,'submit':True,'forbidden':False},
            {'column':11,'number':0,'href':url,'text':'PAYER','pdf':False,'submit':False,'forbidden':True}]


def test_cfe_metadata_uses_issue_date_and_download_control_not_payment():
    section=downloader.SECTIONS[0]
    cells=['2026','2026','department','commune','nic','type','reference','Rôle général','31/10/2026','15/12/2026','100','PAYER','']
    result=downloader.parse_row(section,'https://cfspro.impots.gouv.fr/adelie2mapi/list','123456789',0,'0',cells,cfe_links())
    assert len(result)==1
    assert result[0].column==7 and result[0].created=='2026-10-31' and result[0].year==2026
    moved=cfe_links();moved[0]['submit']=False;moved[0]['forbidden']=True;moved[0]['text']='PAYER'
    with pytest.raises(RuntimeError,match='no supported'):
        downloader.parse_row(section,'list','123456789',0,'0',cells,moved)


def test_bic_declarations_are_distinct_bundles_and_reject_external_documents():
    section=downloader.SECTIONS[1]
    cells=['2025','period','regime','','initial','EDI','09/05/2026','','','','09/05/2026']
    link={'column':9,'number':0,'href':'https://cfspro.impots.gouv.fr/adelie2mapi/xhtml/impots/rp/formulaires/bic/formulaires.xhtml?idDepot=one','text':'Formulaire(s)','pdf':False}
    one=downloader.parse_row(section,'list','123456789',0,'0',cells,[link])[0]
    cells[0]='2024';two=downloader.parse_row(section,'list','123456789',0,'1',cells,[{**link,'href':link['href'].replace('one','two')}])[0]
    assert one.key!=two.key and one.title=='Déclaration BIC 2025' and two.title=='Déclaration BIC 2024'
    with pytest.raises(RuntimeError,match='outside'):
        downloader.parse_row(section,'list','123456789',0,'0',cells,[{**link,'href':'https://evil.example/formulaires/'}])


def test_document_request_matching_binds_method_origin_path_and_exact_form_action():
    url='https://cfspro.impots.gouv.fr/adelie2mapi/document.xhtml'
    request=SimpleNamespace(method='POST',url=url,post_data='form%3Adownload=one')
    assert downloader._post_matches(request,url,'form:download')
    assert not downloader._post_matches(request,url,'form:pay')
    request.url='https://evil.example/adelie2mapi/document.xhtml'
    assert not downloader._post_matches(request,url,'form:download')
    assert downloader.stable_url(url+';jsessionid=secret?token=secret')==url


def test_print_job_requires_all_forms_and_repetition_indices_for_the_correct_enterprise():
    title='Siren 123456789 - BIC - Déclaration au titre de 2025 : 2031; 2031BIS; 2069RCI(1); 2069RCI(2)'
    forms=['2031','2031BIS','2069RCI(1)','2069RCI(2)']
    assert downloader.print_job_matches(title,'123456789',2025,forms)
    assert not downloader.print_job_matches(title,'987654321',2025,forms)
    assert not downloader.print_job_matches(title,'123456789',2024,forms)
    assert not downloader.print_job_matches(title.replace('2031; ',''),'123456789',2025,forms)
    assert not downloader.print_job_matches(title.replace('; 2069RCI(2)',''),'123456789',2025,forms)


def test_saved_filters_cannot_silently_hide_document_history():
    downloader.ensure_unfiltered(['Toutes','Tous'],['',''])
    with pytest.raises(RuntimeError,match='Clear saved'):
        downloader.ensure_unfiltered(['2026'],[])
    with pytest.raises(RuntimeError,match='Clear saved'):
        downloader.ensure_unfiltered(['Tous'],['2031'])


def test_missing_pagination_widget_cannot_silently_limit_history_to_first_page():
    body=SimpleNamespace(get_attribute=lambda _: 'table_data')
    page=SimpleNamespace(evaluate=lambda *args:None,locator=lambda _:SimpleNamespace(count=lambda:1))
    with pytest.raises(RuntimeError,match='pagination'):
        downloader._page_count(page,body)
    page.evaluate=lambda *args:3
    assert downloader._page_count(page,body)==3


def test_professional_errors_redact_session_and_form_tokens():
    from paperless_import_common.console import safe_error
    message=safe_error(RuntimeError('https://cfspro.impots.gouv.fr/a;jsessionid=abc Cookie: def "javax.faces.ViewState":"sensitive"'))
    assert 'abc' not in message and 'def' not in message and 'sensitive' not in message


@pytest.mark.parametrize('command',['import','sync'])
def test_pro_dry_run_uses_common_import_without_browser_or_remote_writes(tmp_path,monkeypatch,command):
    path=config_file(tmp_path);c=load_config(path)
    with pikepdf.new() as pdf:
        pdf.add_blank_page();output=io.BytesIO();pdf.save(output)
    archive=DocumentArchive(c.pro.download_dir,'impots_pro')
    archive.store(output.getvalue(),source_key='cfe',title='Avis de CFE 2026',source_url='',year=2026,created='2026-10-31')
    archive.checkpoint(complete=True)
    methods=[]
    def handler(request):
        methods.append(request.method);assert request.method=='GET'
        return httpx.Response(200,json={'results':[],'next':None})
    def factory(settings):
        client=PaperlessClient(settings);client.client.close()
        client.client=httpx.Client(base_url=settings.url+'/',transport=httpx.MockTransport(handler))
        return client
    def forbidden(*args,**kwargs):pytest.fail('dry-run must not open browser or download')
    monkeypatch.setenv('PAPERLESS_TOKEN','test-token')
    monkeypatch.setattr(source_import,'PaperlessClient',factory)
    monkeypatch.setattr(cli,'browser_page',forbidden)
    monkeypatch.setattr(downloader,'run',forbidden)
    assert cli.main(['--config',str(path),'--dry-run',command])==0
    report=json.loads(c.common.report_path.read_text())
    assert report['results'][0]['action']=='would_import'
    assert set(methods)=={'GET'}


def test_pro_sync_stops_after_download_failure(tmp_path,monkeypatch):
    path=config_file(tmp_path)
    def fail(*args,**kwargs):raise RuntimeError('download failed')
    def forbidden(*args,**kwargs):pytest.fail('must not import after failed download')
    monkeypatch.setattr(downloader,'run',fail)
    monkeypatch.setattr(cli,'import_archive',forbidden)
    assert cli.main(['--config',str(path),'sync'])==1


def test_pro_import_rejects_incomplete_manifest_before_connecting_to_paperless(tmp_path,monkeypatch):
    path=config_file(tmp_path);c=load_config(path)
    c.pro.download_dir.mkdir();c.common.manifest_path.write_text('{"complete":false,"documents":[]}')
    monkeypatch.setattr(source_import,'PaperlessClient',lambda *_:pytest.fail('must not connect'))
    assert cli.main(['--config',str(path),'--dry-run','import'])==1
