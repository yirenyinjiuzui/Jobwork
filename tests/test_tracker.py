from email.message import EmailMessage
import unittest

from tracker import parse_notice, parse_eml, parse_eml_notice, match_application, apply_notice


PREFIX = 'Company: Example Labs\nRole: Software Intern\nJob ID: JR-123456\n'


class NoticeTests(unittest.TestCase):
    def parse(self, body, received='2026-11-18T14:08:29+08:00'):
        return parse_notice(PREFIX + body, received, 'https://example.com/recruitment/123456')

    def test_reads_explicit_offer_acceptance_cutoffs(self):
        for wording, expected, precision in (
            ('Please accept by 2027-01-05 17:30 HKT.', '2027-01-05T17:30+08:00', 'exact'),
            ('Kindly accept this offer before 2027-01-05.', '2027-01-05', 'date'),
            ('Please accept the offer by 2027-01-05T09:30Z.', '2027-01-05T17:30+08:00', 'exact'),
            ('Start date: 2027-02-01. Please accept by 2027-01-05.', '2027-01-05', 'date'),
        ):
            with self.subTest(wording=wording):
                parsed=self.parse('Formal offer. '+wording)
                self.assertEqual(parsed['status'],'offer')
                self.assertEqual(parsed['deadline'],expected)
                self.assertEqual(parsed['date_precision']['deadline'],precision)

    def test_offer_acceptance_does_not_infer_unrelated_or_ambiguous_cutoffs(self):
        for wording in (
            'We will accept by 2027-01-05.',
            'Please do not accept by 2027-01-05.',
            'Please accept the calendar invitation by 2027-01-05.',
            'Please accept by 2027-01-05 10:00 GMT+25:00.',
            'Please accept by 2027-01-05. Please accept by 2027-01-06.',
            'Terms attached.\n-----Original Message-----\nFormal offer. Please accept by 2027-01-05.',
        ):
            with self.subTest(wording=wording):
                self.assertEqual(self.parse('Formal offer. '+wording)['deadline'],'')
        for wording in ('Online assessment. Please accept by 2027-01-05.',
                        'Interview invitation. Please accept by 2027-01-05.'):
            with self.subTest(wording=wording):
                parsed=self.parse(wording)
                self.assertEqual(parsed['deadline'],'')
                self.assertEqual(parsed['interview_reply_by'],'')

    def test_offer_subject_supplies_context_but_mime_cutoffs_must_agree(self):
        for alternative, expected in (
            ('2027-01-05T09:30Z', '2027-01-05T17:30+08:00'),
            ('2027-01-06T09:30Z', ''),
            ('2027-01-05T09:30Z. Please accept by 2027-01-06', ''),
        ):
            message=EmailMessage()
            message['Subject']='Formal offer'
            message['From']='recruiter@example.invalid'
            message['To']='fixture@example.invalid'
            message['Date']='Sun, 20 Dec 2026 14:00:00 +0800'
            message.set_content('Please accept by 2027-01-05 17:30 HKT.')
            message.add_alternative('<p>Please accept this offer by '+alternative+'.</p>',subtype='html')
            notice=parse_eml_notice(parse_eml(message.as_bytes()),company='Fictional Bay',
                                    title='Software Developer Intern',requisition='HK1')
            self.assertEqual(notice['deadline'],expected)
            self.assertEqual(notice['requires_review'],not expected)

    def test_offer_conflicts_require_manual_review_across_paste_and_mail(self):
        fixtures = (
            ('Please accept by 2027-01-05 or 2027-01-06.', None, ''),
            ('Please accept by 2027-01-05 or 2027-01-05.', None, '2027-01-05'),
            ('Please accept by 2027-01-05.\nDeadline: 2027-01-06.', None, ''),
            ('Please accept by 2027-01-05.\nDeadline: 2027-01-05.', None, '2027-01-05'),
            ('Please accept by 2027-01-06.', '<p>Please accept by 2027-01-05.</p><p>Deadline: 2027-01-06.</p>', ''),
            ('Please accept by 2027-01-05 17:30 HKT.', '<p>Please accept by 2027-01-05T09:30Z.</p><p>Deadline: 2027-01-05 17:30 HKT.</p>', '2027-01-05T17:30+08:00'),
            ('Please accept by 2027-01-05.\nStart date: 2027-02-01.', None, '2027-01-05'),
        )
        for plain, html, expected in fixtures:
            for entry in ('paste', 'eml') if html is None else ('eml',):
                with self.subTest(plain=plain, html=html, entry=entry):
                    kwargs = dict(company='Fictional Bay', title='Software Intern', requisition='HK1')
                    if entry == 'paste':
                        notice = parse_notice('Formal offer.\n'+plain, '2026-12-24 09:00', **kwargs)
                    else:
                        message = EmailMessage()
                        message['Subject'] = 'Formal offer'
                        message.set_content(plain)
                        if html:
                            message.add_alternative(html, subtype='html')
                        notice = parse_eml_notice(parse_eml(message.as_bytes()), '2026-12-24 09:00', **kwargs)
                    self.assertEqual(notice['deadline'], expected)
                    self.assertEqual(bool(notice.get('requires_review')), not expected)
                    self.assertEqual(notice['status'], 'offer' if expected else 'waiting')
                    if not expected:
                        self.assertFalse(notice['has_explicit_status'])
                        applications = [{**kwargs, 'id':'hk'}, {**kwargs, 'requisition':'SZ2', 'id':'sz'}]
                        self.assertIsNone(match_application(notice, applications)['match_id'])
                        self.assertTrue(any('手动确认' in w or '人工核对' in w for w in notice['warnings']))

    def test_offer_alternatives_with_clocks_and_wrapped_clauses(self):
        cases = (
            ('2027-01-06 17:30 HKT or 2027-01-05 17:30 HKT', ''),
            ('2027-01-06T09:30Z or 2027-01-05T09:30Z', ''),
            ('2027-01-05 18:30 HKT or 2027-01-05 17:30 HKT', ''),
            ('2027-01-05 18:30 HKT or 17:30 HKT', ''),
            ('2027-01-06 or by 2027-01-05', ''),
            ('2027-01-06 or\n2027-01-05', ''),
            ('2027-01-05 18:30 HKT or 2027-02-30', ''),
            ('2027-01-05 17:30 HKT or by\n2027-01-05T09:30Z', '2027-01-05T17:30+08:00'),
            ('2027-01-05T09:30Z or 2027-01-05 17:30 HKT', '2027-01-05T17:30+08:00'),
            ('2027-01-05 17:30 (UTC+08:00) or 2027-01-05T09:30Z', '2027-01-05T17:30+08:00'),
            ('2027-01-05 17:30 HKT or contact us for help', '2027-01-05T17:30+08:00'),
        )
        for wording, expected in cases:
            for entry in ('paste', 'eml'):
                with self.subTest(wording=wording, entry=entry):
                    kwargs = dict(received_at='2026-12-24 09:00', company='Fictional Bay',
                                  title='Software Intern', requisition='HK1')
                    body = 'Please accept by ' + wording + '.'
                    if entry == 'paste':
                        notice = parse_notice('Formal offer. ' + body, **kwargs)
                    else:
                        message = EmailMessage()
                        message['Subject'] = 'Formal offer'
                        message.set_content(body)
                        notice = parse_eml_notice(parse_eml(message.as_bytes()), **kwargs)
                    self.assertEqual(notice['deadline'], expected)
                    self.assertEqual(notice['status'], 'offer' if expected else 'waiting')
                    self.assertEqual(bool(notice.get('requires_review')), not expected)
                    if not expected:
                        self.assertIsNone(match_application(notice, [{**kwargs, 'id': 'hk'}])['match_id'])

    def test_offer_alternatives_are_invariant_to_connector_line_wrapping(self):
        pairs = (
            ('2027-01-06', '2027-01-05', ''),
            ('2027-01-06 17:30 HKT', '2027-01-05 17:30 HKT', ''),
            ('2027-01-06T09:30Z', '2027-01-05T09:30Z', ''),
            ('2027-01-05 18:30 HKT', '17:30 HKT', ''),
            ('2027-01-05T09:30Z', '2027-01-05 17:30 HKT', '2027-01-05T17:30+08:00'),
        )
        variants = (' or ', '\nor ', '\nor by ', ' or\n', ' or\nby ',
                    ' or by\n', '\nor\nby\n')
        kwargs = dict(received_at='2026-12-24 09:00', company='Fictional Bay',
                      title='Software Intern', requisition='HK1')
        for first, second, expected in pairs:
            for separator in variants:
                body = 'Please accept by ' + first + separator + second + '.'
                for entry in ('paste', 'eml', 'html-alternative'):
                    with self.subTest(first=first, second=second, separator=separator, entry=entry):
                        if entry == 'paste':
                            notice = parse_notice('Formal offer. ' + body, **kwargs)
                        else:
                            message = EmailMessage()
                            message['Subject'] = 'Formal offer'
                            if entry == 'eml':
                                message.set_content(body)
                            else:
                                message.set_content('Please review the offer terms.')
                                message.add_alternative('<p>' + body.replace('\n', '<br>') + '</p>', subtype='html')
                            notice = parse_eml_notice(parse_eml(message.as_bytes()), **kwargs)
                        self.assertEqual(notice['deadline'], expected)
                        self.assertEqual(notice['status'], 'offer' if expected else 'waiting')
                        self.assertEqual(bool(notice.get('requires_review')), not expected)
                        if not expected:
                            self.assertIsNone(match_application(notice, [{**kwargs, 'id':'hk'}])['match_id'])

        for body in ('Please accept by 2027-01-05 17:30 HKT\nor contact us for help.',
                     'Please accept by 2027-01-05 17:30 HKT.\n\nOr 2027-02-01 is the proposed start date.'):
            self.assertEqual(parse_notice('Formal offer. ' + body, **kwargs)['deadline'], '2027-01-05T17:30+08:00')

    def test_interview_original_stale_after_new_confirmation(self):
        old = self.parse('Interview invitation\nDate/Time: 24 Nov 2026 3:00am (GMT+08:00)', '2026-11-17T14:00:00+08:00')
        new = self.parse('Interview was rescheduled.\nDate/Time: 23 Nov 2026 2:00pm-3:00pm (GMT+08:00) Beijing')
        self.assertEqual(new['requisition'], 'JR-123456')
        self.assertEqual(new['interview_at'], '2026-11-23T14:00+08:00')
        self.assertEqual(old['interview_at'], '2026-11-24T03:00+08:00')
        record = apply_notice(new, apply_notice(old, None))
        self.assertEqual(record['interview_at'], new['interview_at'])
        self.assertEqual(record['last_notice_at'], '2026-11-18T14:08:29+08:00')
        stale = apply_notice(old, record)
        self.assertEqual(stale['interview_at'], new['interview_at'])
        self.assertFalse(stale['update_applied'])
        self.assertFalse(apply_notice(new, record)['update_applied'])

    def test_chinese_reschedule_and_ignore_quoted_history(self):
        notice = parse_notice('公司：甲公司\n岗位：开发实习生\n面试改期：原定2026年11月22日14:30，改到2026年11月23日下午2点30分 香港时间\n'
                              '-----Original Message-----\nInterview invitation\nDate/Time: 2026-11-24 03:00\n')
        self.assertEqual(notice['status'], 'interview')
        self.assertEqual(notice['interview_at'], '2026-11-23T14:30+08:00')

    def test_range_is_not_timezone_offset_and_iso_utc_is(self):
        self.assertEqual(self.parse('Interview invitation\nDate/Time: 2026-11-23 14:00-15:00')['interview_at'], '2026-11-23T14:00+08:00')
        event = self.parse('Interview invitation\nDate/Time: 2026-11-23T06:00:00Z')
        self.assertEqual(event['interview_at'], '2026-11-23T14:00+08:00')
        self.assertEqual(event['date_precision']['interview_at'], 'exact')
        self.assertEqual(self.parse('Interview invitation\nDate/Time: 2026-11-23T14:00-05:00')['interview_at'], '2026-11-24T03:00+08:00')

    def test_invalid_or_ambiguous_timezone_does_not_invent_a_deadline(self):
        for value in ('2026-12-01 10:00 GMT+25:00', '2026-12-01 10:00 UTC+05:99',
                      '2026-12-01T10:00+24:00', '2026-12-01 10:00 UTC+5:3',
                      '2026-12-01 10:00 pst'):
            with self.subTest(value=value):
                notice = self.parse('Online assessment. Deadline: '+value)
                self.assertFalse(notice['deadline'])
                self.assertEqual(notice['date_precision']['deadline'], 'unknown')
                self.assertIn('时区', notice['notes'])
        valid = self.parse('Online assessment. Deadline: 2026-12-01 10:00 GMT+05:30')
        self.assertEqual(valid['deadline'], '2026-12-01T12:30+08:00')
        self.assertEqual(valid['date_precision']['deadline'], 'exact')
        # An explicitly invalid timezone cannot replace an existing confirmed slot.
        old = self.parse('Interview invitation. Date/Time: 2026-12-02 14:00 HKT.', '2026-11-17T10:00+08:00')
        new = self.parse('Interview rescheduled. Date/Time: 2026-12-03 10:00 UTC+25:00')
        self.assertFalse(new['interview_at'])
        self.assertEqual(apply_notice(new, apply_notice(old, None))['interview_at'], old['interview_at'])

    def test_numeric_offset_and_z_are_not_combined(self):
        prefix='Interview rescheduled. Date/Time: 2026-12-03T10:00'
        for suffix in ('-05:30Z.', '+0530z.', '-05:30 Z.', 'Z-05:30.', 'Z UTC+05:30.', ' GMT+05:30Z.', '+00:00Z.', ':00-05:30Z.', '-05:30Z (UTC-05:30).'):
            with self.subTest(suffix=suffix):
                notice=self.parse(prefix+suffix)
                self.assertFalse(notice['interview_at'])
                self.assertEqual(notice['date_precision']['interview_at'],'unknown')
                self.assertIn('数字时区偏移与 UTC 标记 Z 冲突',notice['notes'])
        for suffix,value in (('-05:30.','2026-12-03T23:30+08:00'),('+0530.','2026-12-03T12:30+08:00'),
                             ('Z.','2026-12-03T18:00+08:00'),('z.','2026-12-03T18:00+08:00'),
                             (' GMT+05:30.','2026-12-03T12:30+08:00')):
            with self.subTest(suffix=suffix):
                notice=self.parse(prefix+suffix)
                self.assertEqual(notice['interview_at'],value)
                self.assertEqual(notice['date_precision']['interview_at'],'exact')

    def test_entire_numeric_offset_must_be_valid(self):
        invalid=(' GMT+5.5', ' UTC-3.5', ' UTC+05:30+01:00', ' UTC+05:30extra',
                 ' UTC+05:30 +01:00', ' UTC+05:30 UTC+01:00', ' UTC+05:30 - 01:00',
                 ' UTC+05:30 -01:00', 'Z -01:00', 'Z - 01:00', 'Z UTC+01:00', ' UTC+05:30 GMT- 03:30', '+05:30extra',
                 '+05:30 UTC+01:00', ' UTC+01:00 +05:30', '-0330 GMT+02:00', ' UTC+01:00 -0330',
                 ' GMT+05:30 - 0300', ' GMT+05:30 - 30.5', ' GMT+05:30 - 30minextra', 'Z - 01:00',
                 '+05:30+01:00', ' GMT+5.50', ' UTC+05:30.5')
        for suffix in invalid:
            with self.subTest(suffix=suffix):
                notice=self.parse('Online assessment. Deadline: 2026-12-03T10:00'+suffix+'.')
                self.assertEqual(notice['deadline'],'')
                self.assertEqual(notice['date_precision']['deadline'],'unknown')
                self.assertIn('时区',notice['notes'])
        for suffix,expected in ((' GMT+5.', '2026-12-03T13:00+08:00'),
                                (' (UTC-03:30).','2026-12-03T21:30+08:00'),
                                (' UTC+05:30. Please prepare.','2026-12-03T12:30+08:00'),
                                (' GMT+05:30, please prepare.','2026-12-03T12:30+08:00'),
                                (' GMT+05:30 - video interview.','2026-12-03T12:30+08:00'),
                                ('Z - video interview.','2026-12-03T18:00+08:00'),
                                ('Z - 30 minute video interview.','2026-12-03T18:00+08:00'),
                                (' GMT+05:30 - 30 minute video interview.','2026-12-03T12:30+08:00'),
                                (' GMT+05:30 - 30分钟视频面试','2026-12-03T12:30+08:00'),
                                (' GMT+05:30 - 30min video interview','2026-12-03T12:30+08:00'),
                                ('Z - 30分钟视频面试','2026-12-03T18:00+08:00'),
                                ('Z - 30min video interview','2026-12-03T18:00+08:00'),
                                (' UTC-03:30 - 45-minute technical discussion.','2026-12-03T21:30+08:00'),
                                (' UTC-03:30 - technical discussion.','2026-12-03T21:30+08:00'),
                                ('+0530 - remote.','2026-12-03T12:30+08:00'),
                                ('+0530.','2026-12-03T12:30+08:00')):
            with self.subTest(suffix=suffix):
                notice=self.parse('Online assessment. Deadline: 2026-12-03T10:00'+suffix)
                self.assertEqual(notice['deadline'],expected)
                self.assertEqual(notice['date_precision']['deadline'],'exact')

    def test_distinguishes_interview_and_reply_due_date(self):
        notice = self.parse('Interview is scheduled for 23 Nov 2026 14:00 HKT. Please reply by 21 Nov 2026 17:00 HKT.')
        self.assertEqual(notice['interview_at'], '2026-11-23T14:00+08:00')
        self.assertEqual(notice['interview_reply_by'], '2026-11-21T17:00+08:00')
        self.assertFalse(notice['deadline'])

    def test_only_explicit_reply_deadlines_belong_to_an_interview(self):
        notice = self.parse('面试通知：请于 2026-11-29 15:00 香港时间参加面试，请于 2026-11-28 前回复是否出席。')
        self.assertEqual((notice['interview_at'],notice['interview_reply_by']),('2026-11-29T15:00+08:00','2026-11-28'))
        for extra in ('Application deadline: 2026-11-25.', 'Deadline: 2026-11-25.', 'We will respond by 2026-11-25.'):
            notice = self.parse('Interview invitation. Date/Time: 2026-11-29. '+extra)
            self.assertEqual(notice['interview_at'],'2026-11-29')
            self.assertFalse(notice['interview_reply_by'])
        reminder=self.parse('请于 2026-11-28 前确认是否参加面试。')
        self.assertEqual((reminder['status'],reminder['interview_reply_by']),('interview','2026-11-28'))
        combined=self.parse('Interview invitation. Application deadline: 2026-11-25. Please reply by 2026-11-28. Date/Time: 2026-11-29.')
        self.assertEqual((combined['deadline'],combined['interview_reply_by'],combined['interview_at']),('2026-11-25','2026-11-28','2026-11-29'))

    def test_timezone_belongs_to_its_own_date_on_shared_line(self):
        for body, field in (
            ('Date/Time: 2026-12-01 09:00, RSVP by 2026-12-02 10:00 UTC.', 'interview_at'),
            ('Application deadline: 2026-12-01 09:00, RSVP by 2026-12-02 10:00 UTC.', 'deadline'),
            ('Date/Time: 2026-12-01 09:00-09:45, RSVP by 2 December 2026 10:00 UTC.', 'interview_at'),
        ):
            with self.subTest(body=body):
                notice = self.parse('Interview invitation. '+body)
                self.assertEqual(notice[field], '2026-12-01T09:00+08:00')
                self.assertEqual(notice['date_precision'][field], 'estimated')
                self.assertEqual(notice['interview_reply_by'], '2026-12-02T18:00+08:00')
                self.assertEqual(notice['date_precision']['interview_reply_by'], 'exact')
                self.assertIn('未写明时区', notice['notes'])
        own_zone = self.parse('Interview invitation. Date/Time: 2026-12-01 09:00-09:45 UTC, '
                              'RSVP by 2026-12-02 10:00 HKT.')
        self.assertEqual(own_zone['interview_at'], '2026-12-01T17:00+08:00')
        self.assertEqual(own_zone['date_precision']['interview_at'], 'exact')
        self.assertEqual(own_zone['interview_reply_by'], '2026-12-02T10:00+08:00')

    def test_relative_extension_overrides_original_deadline(self):
        old = self.parse('Online assessment deadline 2026-11-19 09:00 HKT', '2026-11-16T12:00:00+08:00')
        new = self.parse('Online assessment: you have not completed the assessment. Please complete within another 48 hours.')
        self.assertEqual(new['deadline'], '2026-11-20T14:08+08:00')
        self.assertEqual(new['date_precision']['deadline'], 'estimated')
        self.assertEqual(new['status'], 'assessment')
        self.assertEqual(apply_notice(new, apply_notice(old, None))['deadline'], new['deadline'])

    def test_conditional_warning_is_not_rejection_and_calendar_due_is_estimated(self):
        n = self.parse('Online assessment: Please complete within five calendar days. If you do not, your application will be withdrawn.')
        self.assertEqual(n['status'], 'assessment')
        self.assertEqual(n['deadline'], '2026-11-23')
        self.assertEqual(n['date_precision']['deadline'], 'estimated')
        self.assertEqual(self.parse('We regret to inform you that your application was unsuccessful.')['status'], 'closed')

    def test_late_conditional_rejection_preserves_status_and_deadline_context(self):
        warning = 'Your application will be unsuccessful unless you submit your transcript by 2027-01-15 18:00 HKT.'
        for prefix in ('', 'Your application was received. '):
            with self.subTest(prefix=prefix):
                n = self.parse(prefix + warning)
                self.assertTrue(n['requires_review'])
                self.assertFalse(n['has_explicit_status'])
                self.assertFalse(n['deadline'])
                self.assertIn('条件性', n['notes'])
                self.assertIn('2027-01-15 18:00 HKT', n['evidence'][0]['quote'])
        n = self.parse('Online assessment deadline 2027-01-15 18:00 HKT. '
                       'Your application will be unsuccessful if you fail to complete it.')
        self.assertEqual(n['status'], 'assessment')
        self.assertEqual(n['deadline'], '2027-01-15T18:00+08:00')
        self.assertFalse(n.get('requires_review'))
        n = self.parse('Your application was unsuccessful. If you wish to apply again, contact us.')
        self.assertEqual(n['status'], 'closed')

    def test_wrapped_conditional_warning_does_not_cross_sentence_or_quote_boundaries(self):
        warning = 'Your application will be unsuccessful if you do not submit your transcript by 2027-01-15 18:00 HKT.'
        for fragment in (' if ', ' you do ', ' by '):
            wrapped = warning.replace(fragment, '\n' + fragment.strip() + ' ', 1)
            with self.subTest(wrapped=wrapped):
                notice = self.parse(wrapped)
                self.assertTrue(notice['requires_review'])
                self.assertFalse(notice['has_explicit_status'])
                self.assertFalse(notice['deadline'])
                self.assertTrue(any('2027-01-15 18:00 HKT' in e['quote'] for e in notice['evidence']))
        for sentence in (warning,
                warning.replace('if you do not', 'unless you'),
                'You will not be shortlisted if you fail to upload your transcript by 2027-01-15 18:00 HKT.'):
            for index, ch in enumerate(sentence):
                if ch == ' ':
                    wrapped = sentence[:index] + '\n' + sentence[index+1:]
                    with self.subTest(pasted=wrapped):
                        notice = self.parse(wrapped)
                        self.assertTrue(notice['requires_review'])
                        self.assertFalse(notice['has_explicit_status'])
                        self.assertFalse(notice['deadline'])
                        self.assertTrue(any(sentence.rstrip('.') in e['quote']
                                            for e in notice['evidence']))
        # A new, independently worded rejection is still a real decision even
        # when the preceding warning has no final punctuation.
        for rejection in ('Your application was unsuccessful.', 'your application was rejected.',
                          'We regret to inform you that your application was unsuccessful.',
                          'unfortunately, your application was unsuccessful.'):
            body = warning.rstrip('.') + '\n' + rejection
            with self.subTest(independent=rejection):
                self.assertEqual(self.parse(body)['status'], 'closed')
                msg = EmailMessage()
                msg['Subject'] = 'Recruitment result'
                msg.set_content(PREFIX + body)
                n = parse_eml_notice(parse_eml(msg.as_bytes()))
                self.assertEqual(n['status'], 'closed')
                self.assertFalse(n['requires_review'])
        # Paragraph or MIME part boundaries are not continuation whitespace.
        for boundary in ('\n\n', '\n> quote\n'):
            body = warning.split(' by ')[0] + ' by' + boundary + '2027-01-15 18:00 HKT.'
            n = self.parse(body)
            self.assertTrue(n['requires_review'])
            self.assertFalse(any('2027-01-15' in e['quote']
                                 for e in n['evidence'] if e['field'] == '条件性结果'))
        msg = EmailMessage()
        msg['Subject'] = 'Recruitment documents'
        msg.set_content(PREFIX + warning.split(' by ')[0] + ' by')
        msg.add_alternative('<p>2027-01-15 18:00 HKT.</p>', subtype='html')
        n = parse_eml_notice(parse_eml(msg.as_bytes()))
        self.assertTrue(n['requires_review'])
        self.assertFalse(any('2027-01-15' in e['quote']
                             for e in n['evidence'] if e['field'] == '条件性结果'))
        for boundary in ('.\n', '\n\n', '\n> quoted material\n'):
            with self.subTest(boundary=boundary):
                body = 'Your application will be unsuccessful' + boundary + 'If you wish to apply again, contact us.'
                n = self.parse(body)
                self.assertEqual(n['status'], 'closed')
                msg = EmailMessage()
                msg['Subject'] = 'Recruitment result'
                msg.set_content(PREFIX + body)
                eml = parse_eml_notice(parse_eml(msg.as_bytes()))
                self.assertEqual(eml['status'], 'closed')
                self.assertFalse(eml['requires_review'])
        for boundary in ('</p><p>', '<blockquote>old message</blockquote>'):
            msg = EmailMessage()
            msg['Subject'] = 'Recruitment result'
            msg.set_content('<div>Company: Example Labs</div><div>Role: Software Intern</div>'
                '<div>Job ID: JR-123456</div><p>Your application will be unsuccessful'
                + boundary + 'If you wish to apply again, contact us.</p>', subtype='html')
            n = parse_eml_notice(parse_eml(msg.as_bytes()))
            self.assertEqual(n['status'], 'closed')
            self.assertFalse(n['requires_review'])
        n = self.parse('Online assessment deadline 2027-01-15 18:00 HKT.\n'
                       'Your application will be unsuccessful\nif you fail to complete it.')
        self.assertEqual(n['status'], 'assessment')
        self.assertEqual(n['deadline'], '2027-01-15T18:00+08:00')
        self.assertFalse(n.get('requires_review'))

    def test_relative_date_without_anchor_and_business_days(self):
        rm = self.parse('Complete the online assessment within 48 hOurS.', None)
        self.assertFalse(rm['deadline'])
        self.assertIn('相对期限需要已核实的通知时间', rm['notes'])
        self.assertFalse(self.parse('Online assessment due within 5 business days.')['deadline'])

    def test_interview_options_do_not_prefer_the_only_explicit_timezone(self):
        options = (
            '2026-12-19 15:00 HKT or 2026-12-20 14:00',
            '2026-12-20 14:00 or 2026-12-19 15:00 HKT',
            '2026年12月19日15:00 香港时间 或 2026年12月20日14:00',
        )
        for option in options:
            with self.subTest(option=option):
                notice = self.parse(f'Interview rescheduled.\nDate/Time: {option}.\n'
                                    'Please reply by 2026-12-16 22:00 HKT.')
                self.assertEqual(notice['interview_at'], '')
                self.assertEqual(notice['interview_reply_by'], '2026-12-16T22:00+08:00')
                self.assertIn('检测到多个可能的面试时间，请手动确认。', notice['warnings'])

    def test_interview_options_with_the_same_instant_are_not_ambiguous(self):
        notice = self.parse('Interview rescheduled.\n'
                            'Date/Time: 2026-12-19 07:00 UTC or 2026-12-19 15:00.')
        self.assertEqual(notice['interview_at'], '2026-12-19T15:00+08:00')
        self.assertNotIn('检测到多个可能的面试时间，请手动确认。', notice['warnings'])

    def test_ambiguous_dates_not_auto_selected(self):
        due = self.parse('Online assessment. Deadline: 2026-11-20 12:00 HKT or 2026-11-22 12:00 HKT.')
        self.assertFalse(due['deadline'])
        self.assertIn('多个', due['notes'])

    def test_completed_assessment_not_in_today_queue_and_does_not_downgrade_interview(self):
        assessment = self.parse('Online assessment deadline 2026-11-19 09:00 HKT')
        completed = self.parse('Your online assessment has been successfully completed.', '2026-11-19T02:00:00Z')
        revised = apply_notice(completed, apply_notice(assessment, None))
        self.assertTrue(completed['completion'])
        self.assertEqual(revised['status'], 'waiting')
        self.assertFalse(revised['deadline'])
        scheduled = self.parse('Interview invitation\nDate/Time: 23 Nov 2026 2:00pm HKT')
        self.assertFalse(apply_notice(completed, apply_notice(scheduled, None))['update_applied'])

    def test_interview_cancelled_not_rejected(self):
        scheduled = self.parse('Interview invitation\nDate/Time: 23 Nov 2026 2:00pm HKT')
        cancelled = self.parse('Your interview has been cancelled.', '2026-11-19T03:00:00Z')
        revised = apply_notice(cancelled, apply_notice(scheduled, None))
        self.assertEqual(revised['status'], 'interview')
        self.assertEqual(revised['interview_at'], '')


class MatchTests(unittest.TestCase):
    def test_exact_id_company_and_distinct_roles(self):
        entries = [
            {'id': 1, 'company': 'Example', 'title': 'Intern', 'requisition': 'JR-0001'},
            {'id': 2, 'company': 'Example', 'title': 'Intern', 'requisition': 'JR-0002'},
            {'id': 3, 'company': 'Different', 'title': 'Intern', 'requisition': 'JR-0003'},
        ]
        self.assertEqual(match_application({'company': ' ＥＸＡＭＰＬＥ ', 'requisition': 'jr-0002'}, entries)['match_id'], 2)
        self.assertIsNone(match_application({'company': 'Example', 'requisition': 'JR_0002'}, entries)['match_id'])
        self.assertTrue(match_application({'company': 'Example', 'title': 'Intern'}, entries)['ambiguous'])
        self.assertIsNone(match_application({'company': 'Example', 'title': 'Intern', 'requisition': 'JR-0003'}, entries)['match_id'])
        self.assertIsNone(match_application({'requisition': 'JR-0003'}, entries)['match_id'])

    def test_exact_unique_title_can_backfill_missing_job_id(self):
        entries = [{'id': 1, 'company': 'Sample', 'title': 'Software Intern', 'requisition': ''}]
        n = {'company': 'Sample', 'requisition': '981', 'title': 'Software Intern', 'status': 'interview'}
        self.assertEqual(match_application(n, entries)['match_id'], 1)
        self.assertEqual(apply_notice(n, entries[0])['requisition'], '981')


class EmlTests(unittest.TestCase):
    def test_interview_subject_and_body_reply_deadline(self):
        msg = EmailMessage()
        msg['Subject'] = 'Interview invitation'
        msg.set_content(PREFIX + 'Please reply by 2026-11-28.')
        notice = parse_eml_notice(parse_eml(msg.as_bytes()))
        self.assertEqual(notice['interview_reply_by'], '2026-11-28')
        self.assertFalse(notice['deadline'])
        self.assertFalse(notice['interview_at'])

    def test_html_mail_stripped_and_sender_date_converted(self):
        eml = EmailMessage()
        eml['Subject'] = 'Interview confirmation'
        eml['From'] = 'Recruitment <recruiter@example.test>'
        eml['Date'] = 'Wed, 18 Nov 2026 14:08:29 +0000'
        eml.set_content('<div>Company: Example Labs</div><div>Role: Software Intern</div>'
                        '<p>Date/Time: 23 Nov 2026 2:00pm (GMT+08:00)</p><script>unsafe</script>', subtype='html')
        decoded = parse_eml(eml.as_bytes())
        self.assertEqual(decoded['received_at'], '2026-11-18T22:08:29+08:00')
        self.assertNotIn('unsafe', decoded['text'])
        notice = parse_notice(decoded['text'], decoded['received_at'])
        self.assertEqual(notice['company'], 'Example Labs')
        self.assertEqual(notice['interview_at'], '2026-11-23T14:00+08:00')

    def test_non_email_rejected(self):
        with self.assertRaises(ValueError):
            parse_eml(b'Not a mail message.')


if __name__ == '__main__':
    unittest.main()
