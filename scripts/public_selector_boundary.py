"""Final-byte selector validation; no publication side effects."""
import re
import unittest

FORBIDDEN = frozenset('layereddiagnostics rejectedcoursestarttimes sourceeventid sourceids sourcerow rawsource projectedsources studentemail studentphone studentname roster registrationcountsource sourcesessionids edgeids matchedcontainerid'.split())
SOURCE_KEYS = frozenset('role start end courseId resource countAvailable registeredCount'.split())
ISSUE_REASONS = {'missing_directional_travel_rule', 'availability_coverage_unknown'}


def findings(payload):
    result = set()
    stack = [payload]
    while stack:
        item = stack.pop()
        if isinstance(item, dict):
            for key, value in item.items():
                if re.sub('[^a-z0-9]', '', key.lower()) in FORBIDDEN:
                    result.add('internal_field')
                stack.append(value)
        elif isinstance(item, list):
            stack.extend(item)
        elif item == 'private_occupancy_not_public_anchor':
            result.add('private_reason')
    if not isinstance(payload, dict):
        return tuple(sorted(result | {'schema', 'geometry', 'sources', 'issues'}))
    if payload.get('schemaVersion') != 'selector-resolved-availability.v1':
        result.add('schema')
    landscape = payload.get('layeredLandscape')
    if not isinstance(landscape, dict):
        landscape = {}
    if landscape.get('schemaVersion') != 'public-layered-landscape.v1' or landscape.get('occupiedBlocks') != []:
        result.add('geometry')
    sources = landscape.get('sources')
    if not isinstance(sources, list):
        result.add('sources')
    else:
        for row in sources:
            if (not isinstance(row, dict) or set(row) != SOURCE_KEYS
                or row['role'] not in ('anchor', 'blocking')
                or not all(isinstance(row[k], str) for k in ('start', 'end', 'courseId'))
                or (row['resource'] is not None and not isinstance(row['resource'], str))
                or type(row['countAvailable']) is not bool
                or (row['registeredCount'] is not None and (type(row['registeredCount']) is not int or row['registeredCount'] < 0))):
                result.add('source_shape')
    issues = payload.get('reconciliationIssues')
    if not isinstance(issues, list):
        result.add('issues')
    else:
        for row in issues:
            if (not isinstance(row, dict) or not set(row) <= {'reason', 'start'}
                or row.get('reason') not in tuple(ISSUE_REASONS)
                or ('start' in row and (not isinstance(row['start'], str) or not re.fullmatch(r'\d{4}-\d{2}-\d{2}', row['start'])))):
                result.add('issue_shape')
    return tuple(sorted(result))


def require_public_boundary(payload):
    """Call after loading final serialized JSON; error contains fixed labels only."""
    problems = findings(payload)
    if problems:
        raise ValueError('public selector boundary: ' + ','.join(problems))


class BoundaryTests(unittest.TestCase):
    def base(self):
        return {'schemaVersion':'selector-resolved-availability.v1', 'layeredLandscape':{'schemaVersion':'public-layered-landscape.v1','occupiedBlocks':[], 'sources':[{'role':'anchor','start':'2030-01-01T11:30','end':'2030-01-01T13:30','courseId':'fixture','resource':None,'countAvailable':True,'registeredCount':1}]},'reconciliationIssues':[], 'dates':[]}

    def test_valid(self):
        require_public_boundary(self.base())

    def test_nested_fields(self):
        for field in ('source_session_ids','EDGE_IDS','student-name','matchedContainerId','layeredDiagnostics'):
            p = self.base(); p['dates'] = [{'nested':[{field:'fixture'}]}]
            self.assertEqual(findings(p), ('internal_field',))

    def test_source_types(self):
        for key, value in [('registeredCount', True),('registeredCount', -1),('registeredCount', 1.5),('countAvailable', 1),('resource', {}),('role', []),('start', None)]:
            p = self.base(); p['layeredLandscape']['sources'][0][key] = value
            self.assertEqual(findings(p), ('source_shape',))

    def test_missing_source_key(self):
        p = self.base(); del p['layeredLandscape']['sources'][0]['resource']
        self.assertEqual(findings(p), ('source_shape',))

    def test_bad_issues(self):
        for row in ({'reason':{}},{'reason':'availability_coverage_unknown','start':'2030-01-01T01:00'},{'reason':'availability_coverage_unknown','other':'fixture'}):
            p = self.base(); p['reconciliationIssues'] = [row]
            self.assertEqual(findings(p), ('issue_shape',))

    def test_allowed_issue(self):
        p = self.base(); p['reconciliationIssues'] = [{'reason':'availability_coverage_unknown','start':'2030-01-01'}]
        require_public_boundary(p)

    def test_reason_any_depth_and_geometry(self):
        p = self.base(); p['dates'] = [[['private_occupancy_not_public_anchor']]]; p['layeredLandscape']['occupiedBlocks'] = [{}]
        self.assertEqual(findings(p), ('geometry','private_reason'))

    def test_error_redacted(self):
        p = self.base(); p['dates'] = [{'studentName':'fixture-sensitive-value'}]
        with self.assertRaisesRegex(ValueError, '^public selector boundary: internal_field$'):
            require_public_boundary(p)

    def test_non_object(self):
        self.assertEqual(findings(None), ('geometry','issues','schema','sources'))


if __name__ == '__main__':
    unittest.main()
