"""BambooHR API-key adapter. Missing eligibility fields fail closed."""
import os
from urllib.parse import quote
import requests

class EligibilityError(ValueError):
    def __init__(self,code,message):
        self.code=code
        super().__init__(message)

class BambooHRRequestError(RuntimeError):
    def __init__(self,code):
        self.code=code
        super().__init__(code)

def failure_code(error):
    """Log controlled reason codes only, never raw provider exceptions or secrets."""
    return error.code if isinstance(error,(EligibilityError,BambooHRRequestError)) else 'UNEXPECTED_LOOKUP_ERROR'

class BambooHR:
    def base(self):
        domain=os.getenv('BAMBOOHR_COMPANY_DOMAIN','')
        if not domain or not all(c.isalnum() or c=='-' for c in domain):raise EligibilityError('DOMAIN_NOT_CONFIGURED','Configure BambooHR company domain.')
        if not os.getenv('BAMBOOHR_API_KEY'):raise EligibilityError('API_KEY_NOT_CONFIGURED','Configure BambooHR API key.')
        return f'https://{domain}.bamboohr.com/api/v1'
    def get(self,path,**params):
        url=self.base()+path
        try:
            r=requests.get(url,params=params,auth=(os.environ['BAMBOOHR_API_KEY'],'x'),headers={'Accept':'application/json'},timeout=20)
            r.raise_for_status()
        except requests.HTTPError as error:
            status=error.response.status_code if error.response is not None else 'UNKNOWN'
            raise BambooHRRequestError('BAMBOOHR_HTTP_'+str(status)) from None
        except requests.RequestException:
            raise BambooHRRequestError('BAMBOOHR_CONNECTION_FAILED') from None
        try:return r.json()
        except ValueError:raise BambooHRRequestError('BAMBOOHR_INVALID_JSON') from None
    def directory(self):return self.get('/employees/directory').get('employees',[])
    def employee(self,employee_id):
        field=os.getenv('BAMBOOHR_PERMANENT_FIELD','employmentHistoryStatus')
        fields=list(dict.fromkeys(['firstName','lastName','workEmail','employeeNumber','status','hireDate','location',field]))
        record=self.get('/employees/'+quote(str(employee_id),safe=''),fields=','.join(fields),onlyCurrent='true')
        permanent={x.strip().casefold() for x in os.getenv('BAMBOOHR_PERMANENT_VALUES','Permanent').split(',') if x.strip()}
        if not record.get('status'):raise EligibilityError('ACTIVE_STATUS_UNAVAILABLE','Active status is missing or not readable by the API-key owner.')
        if str(record['status']).strip().casefold()!='active':raise EligibilityError('EMPLOYEE_NOT_ACTIVE','Employee is not Active.')
        if not record.get(field):raise EligibilityError('PERMANENT_FIELD_UNAVAILABLE','Permanent employment field is missing, blank or not readable. Confirm the field alias and API permissions.')
        if str(record[field]).strip().casefold() not in permanent:raise EligibilityError('PERMANENT_VALUE_MISMATCH','Employment value does not match the configured permanent values.')
        email=str(record.get('workEmail') or '').strip().lower()
        if '@' not in email:raise EligibilityError('WORK_EMAIL_UNAVAILABLE','A valid BambooHR work email is required.')
        name=' '.join(str(record.get(k) or '').strip() for k in ['firstName','lastName']).strip()
        if not name:raise EligibilityError('EMPLOYEE_NAME_UNAVAILABLE','Employee name is missing.')
        domain=os.environ['BAMBOOHR_COMPANY_DOMAIN']
        return dict(sub=f'bamboo:{domain}:{record["id"]}',bamboo_id=str(record['id']),email=email,name=name,employee_id=str(record.get('employeeNumber') or record['id']),location=record.get('location') or '',hire_date=record.get('hireDate'),active=True,permanent=True)
    def find_email(self,email):
        email=email.strip().lower();directory=self.directory()
        if directory and not any(x.get('workEmail') for x in directory):raise EligibilityError('DIRECTORY_EMAIL_UNAVAILABLE','The directory does not expose workEmail. Check company directory sharing and API-key access.')
        matches=[x for x in directory if str(x.get('workEmail') or '').strip().lower()==email]
        if not matches:raise EligibilityError('EMAIL_NOT_FOUND','No directory entry matches that work email. Hidden directory entries cannot use this lookup.')
        if len(matches)>1:raise EligibilityError('DUPLICATE_WORK_EMAIL','More than one directory entry uses that work email.')
        user=self.employee(matches[0]['id'])
        if user['email']!=email:raise EligibilityError('WORK_EMAIL_CHANGED','Work email differs between the directory and employee record.')
        return user
    def admin_candidates(self):
        """Directory candidates only. Validate selected records before granting access."""
        domain=os.getenv('BAMBOOHR_COMPANY_DOMAIN','');candidates=[]
        for record in self.directory():
            employee_id=str(record.get('id') or '')
            email=str(record.get('workEmail') or '').strip().lower()
            if not employee_id or '@' not in email:continue
            name=str(record.get('displayName') or '').strip() or ' '.join(str(record.get(k) or '').strip() for k in ['firstName','lastName']).strip() or email
            candidates.append(dict(sub=f'bamboo:{domain}:{employee_id}',bamboo_id=employee_id,name=name,email=email))
        return candidates

    def eligible_users(self):
        users=[]
        for record in self.directory():
            try:users.append(self.employee(record['id']))
            except ValueError:continue
        return users
