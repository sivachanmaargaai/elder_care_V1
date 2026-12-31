import 'dart:async';
import 'dart:convert';
import 'dart:math' as math;

import 'package:elder_care/app/routes/app_tab_shell.dart';
import 'package:elder_care/app/theme/app_theme.dart';
import 'package:elder_care/features/auth/presentation/screens/account_screen.dart';
import 'package:elder_care/features/dashboard/data/repositories/dashboard_mock_repository.dart';
import 'package:elder_care/features/dashboard/presentation/screens/family_dashboard_screen.dart';
import 'package:elder_care/features/onboarding/domain/family_setup.dart';
import 'package:elder_care/features/records/data/repositories/lab_report_api_repository.dart';
import 'package:elder_care/features/records/domain/entities/lab_report.dart';
import 'package:elder_care/features/records/presentation/screens/live_health_insights_screen.dart';
import 'package:elder_care/features/records/presentation/screens/report_assistant_screen.dart';
import 'package:elder_care/shared/widgets/app_tab_scope.dart';
import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';

import 'live_lab_report_test.dart' as fixtures;
import 'support/auth_api_fakes.dart';

const _secondPatient = PatientChoice(
  id: 'patient-2',
  name: 'Lakshmi Demo',
  relationship: 'mother',
);

Map<String, dynamic> _readySummaryResponse() => {
  'summary_status': 'completed',
  'analysis_status': 'completed',
  'analysis_mode': 'synthetic_poc',
  'is_synthetic': true,
  'ready_for_synthetic_llm_test': true,
  'ready_for_patient_facing_llm': false,
  'summary': {
    'latest_report_date': '2026-12-11',
    'headline': 'Synthetic demo summary',
    'overall_overview': 'Overview',
    'normal': const [],
    'need_focus': const [],
    'questions_for_doctor': const [],
    'disclaimer': 'Synthetic test data only.',
  },
};

double _contrastRatio(Color a, Color b) {
  final la = a.computeLuminance();
  final lb = b.computeLuminance();
  final lighter = math.max(la, lb);
  final darker = math.min(la, lb);
  return (lighter + 0.05) / (darker + 0.05);
}

void main() {
  testWidgets(
    'ReportAssistantScreen composer disables autofill and stays readOnly (not disabled) while sending',
    (tester) async {
      final sendCompleter = Completer<void>();
      var turnCalls = 0;

      final auth = await fixtures.signedIn((request) async {
        if (request.url.path.endsWith('/chatbot/conversations') &&
            request.method == 'POST') {
          final body = jsonDecode(request.body) as Map<String, dynamic>;
          return apiResponse({
            ...body,
            'id': 'chat-autofill-1',
            'patient_profile_id': fixtures.patient.id,
          }, 201);
        }
        if (request.url.path.endsWith(
          '/${LabReportApiRepository.patientChatMessagePath}',
        )) {
          turnCalls++;
          await sendCompleter.future;
          return apiResponse({
            'conversation_id': 'chat-autofill-1',
            'model': 'mock-model',
            'synthetic_test_only': true,
            'user_message': {
              'id': 'u-$turnCalls',
              'conversation_id': 'chat-autofill-1',
              'sequence': 1,
              'role': 'user',
              'content': 'Check LDL',
              'evidence': const [],
              'answer_kind': null,
              'created_at': '2026-12-30T10:00:00Z',
            },
            'assistant_message': {
              'id': 'a-$turnCalls',
              'conversation_id': 'chat-autofill-1',
              'sequence': 2,
              'role': 'assistant',
              'content': 'LDL is 103 mg/dL.',
              'evidence': const [],
              'answer_kind': 'report_answer',
              'created_at': '2026-12-30T10:00:01Z',
            },
          });
        }
        return apiResponse([]);
      });

      await tester.pumpWidget(
        MaterialApp(
          theme: AppTheme.darkTheme,
          home: ReportAssistantScreen(
            repository: LabReportApiRepository(auth),
            initialPatient: fixtures.patient,
          ),
        ),
      );
      await tester.pumpAndSettle();

      final initialField = tester.widget<TextField>(find.byType(TextField));
      expect(initialField.autofillHints, isNull);
      expect(initialField.enabled, isNot(isFalse));
      expect(initialField.readOnly, isFalse);

      await tester.enterText(find.byType(TextField), 'Check LDL');
      await tester.pump();
      await tester.tap(find.byIcon(Icons.send_rounded));
      await tester.pump();

      final sendingField = tester.widget<TextField>(find.byType(TextField));
      expect(sendingField.autofillHints, isNull);
      expect(sendingField.enabled, isNot(isFalse));
      expect(sendingField.readOnly, isTrue);

      sendCompleter.complete();
      await tester.pumpAndSettle();

      final doneField = tester.widget<TextField>(find.byType(TextField));
      expect(doneField.readOnly, isFalse);
      expect(find.text('LDL is 103 mg/dL.'), findsOneWidget);
      expect(tester.takeException(), isNull);
    },
  );

  testWidgets(
    'LiveHealthInsightsScreen passes owned profiles to ReportAssistantScreen and switching resets conversation',
    (tester) async {
      var createdConvs = 0;
      final auth = await fixtures.signedIn((request) async {
        if (request.url.path.endsWith('/hybrid-summary')) {
          return apiResponse(_readySummaryResponse());
        }
        if (request.url.path.endsWith('/hybrid-analysis')) {
          return apiResponse({'analysis_status': 'completed'});
        }
        if (request.url.path.endsWith('/patient-profiles/')) {
          return apiResponse([
            {
              'id': fixtures.patient.id,
              'full_name': fixtures.patient.name,
              'relationship_type': fixtures.patient.relationship,
            },
            {
              'id': _secondPatient.id,
              'full_name': _secondPatient.name,
              'relationship_type': _secondPatient.relationship,
            },
          ]);
        }
        if (request.url.path.endsWith('/chatbot/conversations') &&
            request.method == 'POST') {
          createdConvs++;
          final body = jsonDecode(request.body) as Map<String, dynamic>;
          return apiResponse({...body, 'id': 'conv-$createdConvs'}, 201);
        }
        if (request.url.path.endsWith(
          '/${LabReportApiRepository.patientChatMessagePath}',
        )) {
          final body = jsonDecode(request.body) as Map<String, dynamic>;
          return apiResponse({
            'conversation_id': body['conversation_id'],
            'model': 'mock-model',
            'synthetic_test_only': true,
            'user_message': {
              'id': 'u-$createdConvs',
              'conversation_id': body['conversation_id'],
              'sequence': 1,
              'role': 'user',
              'content': body['message'],
              'evidence': const [],
              'answer_kind': null,
              'created_at': '2026-12-30T10:00:00Z',
            },
            'assistant_message': {
              'id': 'a-$createdConvs',
              'conversation_id': body['conversation_id'],
              'sequence': 2,
              'role': 'assistant',
              'content': 'Reply for ${body['patient_profile_id']}',
              'evidence': const [],
              'answer_kind': 'report_answer',
              'created_at': '2026-12-30T10:00:01Z',
            },
          });
        }
        return apiResponse([]);
      });
      final repo = LabReportApiRepository(auth);

      await tester.pumpWidget(
        MaterialApp(
          theme: AppTheme.lightTheme,
          home: LiveHealthInsightsScreen(
            repository: repo,
            patient: fixtures.patient,
          ),
        ),
      );
      await tester.pumpAndSettle();

      await tester.tap(find.byKey(const ValueKey('report_assistant_dock_button')));
      await tester.pumpAndSettle();

      expect(find.byType(ReportAssistantScreen), findsOneWidget);
      final assistant = tester.widget<ReportAssistantScreen>(
        find.byType(ReportAssistantScreen),
      );
      expect(assistant.patients.map((p) => p.id), [
        fixtures.patient.id,
        _secondPatient.id,
      ]);

      await tester.enterText(find.byType(TextField), 'First patient question');
      await tester.pump();
      await tester.tap(find.byIcon(Icons.send_rounded));
      await tester.pumpAndSettle();
      expect(find.text('Reply for ${fixtures.patient.id}'), findsOneWidget);

      await tester.tap(find.byTooltip('Switch patient'));
      await tester.pumpAndSettle();
      await tester.tap(find.text(_secondPatient.label).last);
      await tester.pumpAndSettle();

      expect(find.text('Reply for ${fixtures.patient.id}'), findsNothing);
      expect(find.text('${_secondPatient.name} · Uploaded reports'), findsOneWidget);
      expect(tester.takeException(), isNull);
    },
  );

  testWidgets(
    'LiveHealthInsightsScreen refuses to open assistant when current patient is absent from owned profiles',
    (tester) async {
      final auth = await fixtures.signedIn((request) async {
        if (request.url.path.endsWith('/hybrid-summary')) {
          return apiResponse(_readySummaryResponse());
        }
        if (request.url.path.endsWith('/hybrid-analysis')) {
          return apiResponse({'analysis_status': 'completed'});
        }
        if (request.url.path.endsWith('/patient-profiles/')) {
          return apiResponse([
            {
              'id': _secondPatient.id,
              'full_name': _secondPatient.name,
              'relationship_type': _secondPatient.relationship,
            },
          ]);
        }
        return apiResponse([]);
      });
      await tester.pumpWidget(
        MaterialApp(
          theme: AppTheme.lightTheme,
          home: LiveHealthInsightsScreen(
            repository: LabReportApiRepository(auth),
            patient: fixtures.patient,
          ),
        ),
      );
      await tester.pumpAndSettle();

      await tester.tap(find.byKey(const ValueKey('report_assistant_dock_button')));
      await tester.pumpAndSettle();

      expect(find.byType(ReportAssistantScreen), findsNothing);
      expect(find.text('This profile is no longer available.'), findsOneWidget);
    },
  );

  testWidgets(
    'AppTabShell dismisses active tooltips when switching tabs',
    (tester) async {
      final tooltipKey = GlobalKey<TooltipState>();
      await tester.pumpWidget(
        MaterialApp(
          home: AppTabShell(
            pages: {
              0: (context) => Scaffold(
                body: Center(
                  child: Column(
                    mainAxisSize: MainAxisSize.min,
                    children: [
                      Tooltip(
                        key: tooltipKey,
                        message: 'Select family member',
                        child: const Text('Tab 0 trigger'),
                      ),
                      ElevatedButton(
                        onPressed: () => AppTabScope.maybeOf(context)!.select(1),
                        child: const Text('Go tab 1'),
                      ),
                    ],
                  ),
                ),
              ),
              1: (_) => const Scaffold(body: Center(child: Text('Tab 1'))),
              2: (_) => const Scaffold(body: SizedBox.shrink()),
              3: (_) => const Scaffold(body: SizedBox.shrink()),
            },
            routes: const {},
          ),
        ),
      );

      tooltipKey.currentState?.ensureTooltipVisible();
      await tester.pump();
      expect(find.text('Select family member'), findsOneWidget);

      await tester.tap(find.text('Go tab 1'));
      await tester.pumpAndSettle();
      expect(find.text('Tab 1'), findsOneWidget);
      expect(find.text('Select family member'), findsNothing);
    },
  );

  testWidgets(
    'Dark theme Logout button achieves WCAG AA contrast (>= 4.5:1)',
    (tester) async {
      await tester.pumpWidget(
        MaterialApp(
          theme: AppTheme.darkTheme,
          home: AccountScreen(
            demoSetup: FamilySetupStore(),
            onDemoLogout: () {},
          ),
        ),
      );
      await tester.pumpAndSettle();

      final logoutFinder = find.ancestor(
        of: find.text('Logout'),
        matching: find.byType(OutlinedButton),
      );
      await tester.ensureVisible(logoutFinder);
      await tester.pumpAndSettle();
      final button = tester.widget<OutlinedButton>(logoutFinder);
      final bg = button.style?.backgroundColor?.resolve({});
      final fg = button.style?.foregroundColor?.resolve({});
      expect(bg, AppTheme.darkTheme.colorScheme.surface);
      expect(fg, AppTheme.darkTheme.colorScheme.error);
      expect(_contrastRatio(fg!, bg!), greaterThanOrEqualTo(4.5));
    },
  );

  testWidgets(
    'FamilyDashboardScreen vital cards render cleanly at 360px and 430px without overflow',
    (tester) async {
      for (final width in [360.0, 430.0]) {
        tester.view.physicalSize = Size(width, 900);
        tester.view.devicePixelRatio = 1.0;
        addTearDown(tester.view.reset);

        await tester.pumpWidget(
          MaterialApp(
            theme: AppTheme.darkTheme,
            home: const FamilyDashboardScreen(
              repository: DashboardMockRepository(),
            ),
          ),
        );
        await tester.pump(const Duration(seconds: 1));
        await tester.pumpAndSettle();

        expect(find.text('Blood Pressure'), findsOneWidget);
        expect(find.text('120/80'), findsOneWidget);
        expect(find.text('mmHg'), findsOneWidget);
        expect(tester.takeException(), isNull, reason: 'Overflow at width=$width');
      }
    },
  );
}
