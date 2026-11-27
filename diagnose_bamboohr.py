"""Read-only local diagnosis. Never sends email or changes login rate limits."""
import argparse,os,sys
from pathlib import Path
from urllib.parse import quote
from dotenv import load_dotenv
from app.bamboohr import BambooHR, failure_code

root=Path(__file__).parent;load_dotenv(root/'.env')
parser=argparse.ArgumentParser(description=__doc__)
parser.add_argument('email',help='Your BambooHR work email')
args=parser.parse_args();email=args.email.strip().lower();b=BambooHR()
print('Company domain:',os.getenv('BAMBOOHR_COMPANY_DOMAIN') or '(missing)')
print('API key:', 'configured (hidden)' if os.getenv('BAMBOOHR_API_KEY') else '(missing)')
field=os.getenv('BAMBOOHR_PERMANENT_FIELD','employmentHistoryStatus')
print('Permanent field alias:',field)
print('Allowed permanent values:',os.getenv('BAMBOOHR_PERMANENT_VALUES','Permanent'))
try:
    directory=b.directory()
    print('Directory accessible: yes')
    print('Directory exposes workEmail:',any(x.get('workEmail') for x in directory))
    matches=[x for x in directory if str(x.get('workEmail') or '').strip().lower()==email]
    print('Matching work-email records:',len(matches))
    if len(matches)==1:
        raw=b.get('/employees/'+quote(str(matches[0]['id']),safe=''),fields=','.join(dict.fromkeys(['status','workEmail','firstName','lastName','hireDate',field])),onlyCurrent='true')
        print('Current status:',repr(raw.get('status','(not returned)')))
        print('Current permanent-field value:',repr(raw.get(field,'(not returned)')))
        print('Employee record email matches:',str(raw.get('workEmail') or '').strip().lower()==email)
        print('Hire date readable:',bool(raw.get('hireDate')))
        print('Name matches initial admin:', ' '.join(str(raw.get(k) or '').strip() for k in ['firstName','lastName']).casefold()=='marlon lewis')
    b.find_email(email)
    print('PASS: employee is eligible. This command did not send an email. After any rate-limit cooldown, request a code once in the app.')
except Exception as error:
    reason=failure_code(error);print('FAILED:',reason)
    hints={
      'DOMAIN_NOT_CONFIGURED':'Set BAMBOOHR_COMPANY_DOMAIN to the part before .bamboohr.com, without https://.',
      'API_KEY_NOT_CONFIGURED':'Set BAMBOOHR_API_KEY in the project .env.',
      'BAMBOOHR_HTTP_401':'Check the API key and company domain.',
      'BAMBOOHR_HTTP_403':'Check API-key permissions, directory sharing and any temporary API blocking.',
      'BAMBOOHR_HTTP_404':'Check the domain, endpoint and employee visibility.',
      'EMAIL_NOT_FOUND':'Confirm this exact work email in BambooHR and that the employee is published in the directory.',
      'DIRECTORY_EMAIL_UNAVAILABLE':'Enable directory work-email sharing or extend the lookup to an approved roster API.',
      'ACTIVE_STATUS_UNAVAILABLE':'Grant the API-key owner permission to read current employee status.',
      'EMPLOYEE_NOT_ACTIVE':'Review the employee status in BambooHR. Do not bypass eligibility.',
      'PERMANENT_FIELD_UNAVAILABLE':'Confirm the field alias and grant field read permission to the API-key owner.',
      'PERMANENT_VALUE_MISMATCH':'Confirm the returned employment value really means permanent, then set BAMBOOHR_PERMANENT_VALUES to the approved exact value.',
    }
    print('Next step:',hints.get(reason,'Check connection/configuration and field permissions. Raw provider errors are not printed to avoid exposing credentials.'))
    if reason in ['PERMANENT_FIELD_UNAVAILABLE','PERMANENT_VALUE_MISMATCH']:
        try:
            fields=b.get('/meta/fields')
            print('Potential employment field aliases (metadata only):')
            for item in fields:
                label=str(item.get('name',''));alias=str(item.get('alias',''))
                if any(word in (label+' '+alias).lower() for word in ['employ','permanent','status']):print(' ',repr(label),'alias=',repr(alias),'id=',repr(item.get('id')))
        except Exception as error:print('Field metadata check:',failure_code(error))
    sys.exit(1)
