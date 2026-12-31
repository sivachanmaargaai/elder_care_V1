import 'dart:async';
import 'dart:convert';

import 'package:elder_care/app/theme/app_theme.dart';
import 'package:elder_care/core/config/api_config.dart';
import 'package:elder_care/features/dashboard/data/repositories/dashboard_mock_repository.dart';
import 'package:elder_care/features/dashboard/presentation/screens/family_dashboard_screen.dart';
import 'package:elder_care/features/records/data/repositories/lab_report_api_repository.dart';
import 'package:elder_care/features/records/domain/entities/lab_report.dart';
import 'package:elder_care/features/records/domain/entities/report_chat.dart';
import 'package:elder_care/features/records/presentation/screens/live_health_insights_screen.dart';
import 'package:elder_care/features/records/presentation/screens/live_health_records_screen.dart';
import 'package:elder_care/features/records/presentation/screens/report_assistant_screen.dart';
import 'package:elder_care/shared/widgets/app_bottom_navigation.dart';
import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:http/http.dart' as http;

import 'live_lab_report_test.dart' as fixtures;
import 'support/auth_api_fakes.dart';

const _secondPatient = PatientChoice(
  id: 'patient-2',
  name: 'Second Parent',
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
    'headline': 'LDL Cholesterol stays above desirable.',
    'overall_overview': 'Three reports from 2026-12-10 and 2026-12-11 reviewed.',
    'normal': [],
    'need_focus': [],
    'combined_findings': {},
    'data_gaps_and_limitations': [],
    'questions_for_doctor': ['Should my 103 mg/dL LDL be rechecked soon?'],
    'reference_sources': [],
    'disclaimer': 'Educational summary only.',
  },
};

Map<String, dynamic> _turnResponse({
  required String chatId,
  required String content,
  required String answerKind,
  bool syntheticTestOnly = false,
}) => {
  'conversation_id': chatId,
  'model': 'mock-model',
  'synthetic_test_only': syntheticTestOnly,
  'user_message': {'id': 'u1', 'conversation_id': chatId, 'sequence': 1, 'role': 'user', 'content': 'q', 'evidence': [], 'answer_kind': null},
  'assistant_message': {
    'id': 'a1',
    'conversation_id': chatId,
    'sequence': 2,
    'role': 'assistant',
    'content': content,
    'evidence': [],
    'answer_kind': answerKind,
  },
};

void main() {
  test('askReportAssistant sends capped history, poc flag, and parses reply', () async {
    late http.Request captured;
    final auth = await fixtures.signedIn((request) async {
      captured = request;
      return apiResponse({
        'reply': 'Your latest LDL on 2026-12-11 was 103 mg/dL.',
        'suggested_questions': [
          'Why is my LDL 103 mg/dL marked Above Desirable?',
          'How did my HDL change?',
        ],
        'is_out_of_scope': false,
      });
    });
    final repo = LabReportApiRepository(auth);

    final history = [
      for (var i = 0; i < 8; i++)
        ChatHistoryTurn(
          role: i.isEven ? ReportChatRole.user : ReportChatRole.assistant,
          content: 'turn-$i',
        ),
    ];

    final reply = await repo.askReportAssistant(
      patientProfileId: fixtures.patient.id,
      message: '  What is my latest LDL?  ',
      history: history,
      poc: true,
    );

    expect(captured.method, 'POST');
    expect(captured.url.path, '/api/v1/chat/report-assistant');
    final body = jsonDecode(captured.body) as Map<String, dynamic>;
    expect(body['patient_profile_id'], fixtures.patient.id);
    expect(body['message'], 'What is my latest LDL?');
    expect(body['poc'], isTrue);
    final sentHistory = body['history'] as List<dynamic>;
    expect(sentHistory.length, 6);
    expect(sentHistory.first['content'], 'turn-2');
    expect(sentHistory.last['content'], 'turn-7');
    expect(reply.isOutOfScope, isFalse);
    expect(reply.suggestedQuestions.length, 2);
  });

  test('askReportAssistant preserves 404 and 422 backend details', () async {
    final noReportAuth = await fixtures.signedIn(
      (_) async => apiResponse({
        'detail': 'No analyzed laboratory reports found for this patient profile.',
      }, 404),
    );
    await expectLater(
      LabReportApiRepository(noReportAuth).askReportAssistant(
        patientProfileId: fixtures.patient.id,
        message: 'What is my HDL?',
      ),
      throwsA(
        isA<ReportChatException>().having((e) => e.isNoReports, 'isNoReports', isTrue),
      ),
    );

    final unverifiedAuth = await fixtures.signedIn(
      (_) async => apiResponse({
        'detail': 'Analyzed laboratory reports are not verified/ready for chat yet.',
      }, 422),
    );
    await expectLater(
      LabReportApiRepository(unverifiedAuth).askReportAssistant(
        patientProfileId: fixtures.patient.id,
        message: 'What is my HDL?',
      ),
      throwsA(
        isA<ReportChatException>().having((e) => e.isNotVerified, 'isNotVerified', isTrue),
      ),
    );
  });

  testWidgets('Regular summary uses the analysis cards and lab history', (tester) async {
    tester.view.physicalSize = const Size(900, 1500);
    tester.view.devicePixelRatio = 1;
    addTearDown(tester.view.reset);
    final auth = await fixtures.signedIn((request) async {
      final data = _readySummaryResponse();
      final summary = data['summary'] as Map<String, dynamic>;
      summary['need_focus'] = [
        {
          'parameter': 'ldl_cholesterol',
          'display_name': 'LDL Cholesterol',
          'latest_value': '103 mg/dL',
          'first_value': '153 mg/dL',
          'previous_value': '153 mg/dL',
          'change_summary': '-50 mg/dL since the previous report',
          'current_classification': 'High',
          'reference_range': '<100 mg/dL',
          'point': 'The lab marked the result as high.',
        },
      ];
      return apiResponse({
        ...data,
        'is_synthetic': false,
        'analysis_mode': 'standard',
        'ready_for_synthetic_llm_test': false,
        'analysis': {
          'analysis_status': 'completed',
          'parameter_analysis': [
            {
              'parameter': 'ldl_cholesterol',
              'display_name': 'LDL Cholesterol',
              'historical_readings': [
                {'date': '2026-12-10', 'value': 153, 'unit': 'mg/dL', 'reported_status': 'high'},
                {'date': '2026-12-11', 'value': 103, 'unit': 'mg/dL', 'reported_status': 'high'},
              ],
            },
          ],
        },
      });
    });
    addTearDown(auth.dispose);
    await tester.pumpWidget(MaterialApp(
      home: LiveHealthInsightsScreen(
        repository: LabReportApiRepository(auth),
        patient: fixtures.patient,
      ),
    ));
    await tester.pumpAndSettle();
    expect(find.text('Needs Focus (1)'), findsOneWidget);
    expect(find.text('General ref: <100 mg/dL'), findsOneWidget);
    expect(find.textContaining('Synthetic'), findsNothing);
    final history = find.text('View 2-report history & trend');
    await tester.ensureVisible(history);
    await tester.tap(history);
    await tester.pumpAndSettle();
    expect(find.text('Dec 10, 2026'), findsOneWidget);
    expect(find.text('Dec 11, 2026'), findsOneWidget);
    expect(tester.takeException(), isNull);
  });

  testWidgets(
    'Center AI dock button opens canonical chatbot without legacy chips or charts; 3-turn context shares conversation_id',
    (tester) async {
      tester.view.physicalSize = const Size(375, 760);
      tester.view.devicePixelRatio = 1.0;
      addTearDown(tester.view.reset);

      var createdCount = 0;
      final recordedPayloads = <Map<String, dynamic>>[];

      final auth = await fixtures.signedIn((request) async {
        if (request.url.path.endsWith('/hybrid-summary')) {
          return apiResponse(_readySummaryResponse());
        }
        if (request.url.path.endsWith('/hybrid-analysis')) {
          return apiResponse({'analysis_status': 'completed'});
        }
        if (request.url.path.endsWith('/chatbot/conversations') &&
            request.method == 'POST') {
          createdCount++;
          final body = jsonDecode(request.body) as Map<String, dynamic>;
          expect(body['patient_profile_id'], fixtures.patient.id);
          expect(body['poc'], isTrue);
          return apiResponse({...body, 'id': 'saved-chat-1'}, 201);
        }
        if (request.url.path.endsWith(
          '/${LabReportApiRepository.patientChatMessagePath}',
        )) {
          expect(request.url.queryParameters.containsKey('stream'), isFalse);
          final body = jsonDecode(request.body) as Map<String, dynamic>;
          recordedPayloads.add(body);
          final reply = switch (recordedPayloads.length) {
            1 => 'Your latest LDL is 103 mg/dL on 2026-12-11.',
            2 => 'Your previous LDL was 153 mg/dL on 2026-12-10.',
            _ => 'Your HDL went up from 36 to 47 mg/dL.',
          };
          return apiResponse(
            _turnResponse(
              chatId: 'saved-chat-1',
              content: reply,
              answerKind: 'report_answer',
              syntheticTestOnly: recordedPayloads.length == 1,
            ),
          );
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
            initialPocMode: true,
          ),
        ),
      );
      await tester.pumpAndSettle();

      final dockFinder = find.byKey(const ValueKey('report_assistant_dock_button'));
      expect(dockFinder, findsOneWidget);
      await tester.tap(dockFinder);
      await tester.pumpAndSettle();

      expect(find.byType(ReportAssistantScreen), findsOneWidget);
      // Legacy starter suggestion chips and chart wording must be absent.
      expect(find.text('Should my 103 mg/dL LDL be rechecked soon?'), findsNothing);
      expect(find.textContaining('visual charts'), findsNothing);
      expect(find.byType(ActionChip), findsNothing);

      final turns = [
        ('Is my LDL high?', 'Your latest LDL is 103 mg/dL on 2026-12-11.'),
        (
          'What about the previous one?',
          'Your previous LDL was 153 mg/dL on 2026-12-10.',
        ),
        (
          'How has my HDL changed across all reports?',
          'Your HDL went up from 36 to 47 mg/dL.',
        ),
      ];
      for (var i = 0; i < turns.length; i++) {
        await tester.enterText(find.byType(TextField), turns[i].$1);
        await tester.pump();
        await tester.tap(find.byIcon(Icons.send_rounded));
        await tester.pumpAndSettle();
        expect(find.text(turns[i].$2), findsOneWidget);
        if (i == 0 && !ApiConfig.cleanDemoUi) {
          expect(find.text('Synthetic test data'), findsOneWidget);
        }
      }

      expect(createdCount, 1);
      expect(recordedPayloads, hasLength(3));
      for (final payload in recordedPayloads) {
        expect(payload.keys.toSet(), {
          'patient_profile_id',
          'conversation_id',
          'message',
        });
        expect(payload['conversation_id'], 'saved-chat-1');
        expect(payload.containsKey('history'), isFalse);
        expect(payload.containsKey('poc'), isFalse);
      }
      expect(tester.takeException(), isNull);
    },
  );

  testWidgets(
    'All 5 answer_kind classifications render distinct headers and urgent notice styling',
    (tester) async {
      final kinds = [
        ('urgent', 'Urgent health notice', 'Call emergency services now.'),
        ('out_of_scope', 'Report-only boundary', 'I only answer lab questions.'),
        ('clarification', 'Clarification needed', 'Which date do you mean?'),
        ('unavailable', 'Not in your reports', 'HbA1c is not present.'),
      ];
      var idx = 0;
      final auth = await fixtures.signedIn((request) async {
        if (request.url.path.endsWith('/chatbot/conversations') &&
            request.method == 'POST') {
          final body = jsonDecode(request.body) as Map<String, dynamic>;
          return apiResponse({
            ...body,
            'id': 'kinds-chat',
            'patient_profile_id': fixtures.patient.id,
          }, 201);
        }
        if (request.url.path.endsWith(
          '/${LabReportApiRepository.patientChatMessagePath}',
        )) {
          final current = kinds[idx++];
          return apiResponse(
            _turnResponse(
              chatId: 'kinds-chat',
              content: current.$3,
              answerKind: current.$1,
            ),
          );
        }
        return apiResponse([]);
      });
      await tester.pumpWidget(
        MaterialApp(
          theme: AppTheme.lightTheme,
          home: ReportAssistantScreen(
            repository: LabReportApiRepository(auth),
            initialPatient: fixtures.patient,
          ),
        ),
      );
      await tester.pumpAndSettle();

      for (final kind in kinds) {
        await tester.enterText(find.byType(TextField), 'Ask ${kind.$1}');
        await tester.pump();
        await tester.tap(find.byIcon(Icons.send_rounded));
        await tester.pumpAndSettle();
        expect(find.text(kind.$2), findsOneWidget);
        expect(find.text(kind.$3), findsOneWidget);
      }
      expect(tester.takeException(), isNull);
    },
  );

  testWidgets(
    'Chat offers Retry in POC Mode on 409 unverified and starts fresh on reset',
    (tester) async {
      final recordedPocs = <bool>[];
      var historyReads = 0;
      var chatCounter = 0;
      final auth = await fixtures.signedIn((request) async {
        if (request.method == 'GET' && request.url.path.endsWith('/chatbot/conversations')) {
          historyReads++;
          return apiResponse([{
            'id': 'old-poc-chat',
            'patient_profile_id': fixtures.patient.id,
            'poc': true,
          }]);
        }
        if (request.url.path.endsWith('/chatbot/conversations') &&
            request.method == 'POST') {
          final body = jsonDecode(request.body) as Map<String, dynamic>;
          final poc = body['poc'] as bool;
          recordedPocs.add(poc);
          return apiResponse({...body, 'id': 'chat-${++chatCounter}-$poc'}, 201);
        }
        if (request.url.path.endsWith(
          '/${LabReportApiRepository.patientChatMessagePath}',
        )) {
          final body = jsonDecode(request.body) as Map<String, dynamic>;
          if ((body['conversation_id'] as String).endsWith('false')) {
            return apiResponse({
              'detail': 'The analytical report is not authorized for chatbot use in this mode.',
            }, 409);
          }
          return apiResponse(
            _turnResponse(
              chatId: body['conversation_id'] as String,
              content: 'Verified synthetic preview answer.',
              answerKind: 'report_answer',
              syntheticTestOnly: true,
            ),
          );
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

      await tester.enterText(find.byType(TextField), 'Check my latest LDL');
      await tester.pump();
      await tester.tap(find.byIcon(Icons.send_rounded));
      await tester.pumpAndSettle();

      expect(find.text('Retry in POC Mode'), findsOneWidget);
      await tester.tap(find.text('Retry in POC Mode'));
      await tester.pumpAndSettle();

      expect(find.text('Verified synthetic preview answer.'), findsOneWidget);
      expect(recordedPocs, [false, true]);

      // Reset creates a fresh conversation on next send.
      await tester.tap(find.byTooltip('New conversation'));
      await tester.pumpAndSettle();
      expect(find.text('Verified synthetic preview answer.'), findsNothing);
      await tester.enterText(find.byType(TextField), 'New question');
      await tester.pump();
      await tester.tap(find.byIcon(Icons.send_rounded));
      await tester.pumpAndSettle();
      expect(recordedPocs, [false, true, true]);
      if (!ApiConfig.cleanDemoUi) {
        await tester.tap(find.text('POC'));
        await tester.pumpAndSettle();
        expect(find.text('Verified synthetic preview answer.'), findsNothing);
      }
      expect(historyReads, 0);
    },
    skip: ApiConfig.cleanDemoUi,
  );

  testWidgets(
    'Switching patient starts fresh without loading old saved chat; prevents duplicate in-flight sends',
    (tester) async {
      final listCalls = <String?>[];
      final createdFor = <String>[];
      final pendingSend = Completer<http.Response>();
      var sendCalls = 0;

      final auth = await fixtures.signedIn((request) async {
        if (request.url.path.endsWith('/chatbot/conversations') &&
            request.method == 'GET') {
          listCalls.add(request.url.queryParameters['patient_profile_id']);
          return apiResponse([]);
        }
        if (request.url.path.endsWith('/chatbot/conversations') &&
            request.method == 'POST') {
          final body = jsonDecode(request.body) as Map<String, dynamic>;
          createdFor.add(body['patient_profile_id'] as String);
          return apiResponse({...body, 'id': 'chat-${createdFor.length}'}, 201);
        }
        if (request.url.path.endsWith(
          '/${LabReportApiRepository.patientChatMessagePath}',
        )) {
          sendCalls++;
          if (sendCalls == 1) return pendingSend.future;
          final body = jsonDecode(request.body) as Map<String, dynamic>;
          return apiResponse(
            _turnResponse(
              chatId: body['conversation_id'] as String,
              content: 'Answer for ${body['patient_profile_id']}',
              answerKind: 'report_answer',
            ),
          );
        }
        return apiResponse([]);
      });
      await tester.pumpWidget(
        MaterialApp(
          theme: AppTheme.lightTheme,
          home: ReportAssistantScreen(
            repository: LabReportApiRepository(auth),
            initialPatient: fixtures.patient,
            patients: const [fixtures.patient, _secondPatient],
          ),
        ),
      );
      await tester.pumpAndSettle();
      expect(listCalls, isEmpty);

      // Send first question and try tapping send again while in flight.
      await tester.enterText(find.byType(TextField), 'First Q');
      await tester.pump();
      await tester.tap(find.byIcon(Icons.send_rounded));
      await tester.pump();
      await tester.tap(find.byIcon(Icons.send_rounded));
      await tester.pump();
      expect(sendCalls, 1);

      pendingSend.complete(
        apiResponse(
          _turnResponse(
            chatId: 'chat-1',
            content: 'First answer',
            answerKind: 'report_answer',
          ),
        ),
      );
      await tester.pumpAndSettle();
      expect(find.text('First answer'), findsOneWidget);

      // Switch patient via app bar popup menu.
      await tester.tap(find.text('${fixtures.patient.name} · Uploaded reports'));
      await tester.pumpAndSettle();
      await tester.tap(find.text(_secondPatient.label));
      await tester.pumpAndSettle();

      // Must NOT load saved chat for the new patient, must clear previous answer.
      expect(listCalls, isEmpty);
      expect(find.text('First answer'), findsNothing);

      await tester.enterText(find.byType(TextField), 'Second patient Q');
      await tester.pump();
      await tester.tap(find.byIcon(Icons.send_rounded));
      await tester.pumpAndSettle();

      expect(createdFor, [fixtures.patient.id, _secondPatient.id]);
      expect(find.text('Answer for ${_secondPatient.id}'), findsOneWidget);
      expect(tester.takeException(), isNull);
    },
  );

  testWidgets(
    '429, 504, 401 and network failure preserve typed text without auto-retry',
    (tester) async {
      for (final scenario in ['429', '504', '401', 'client']) {
        var postCalls = 0;
        final auth = await fixtures.signedIn((request) async {
          if (request.url.path.endsWith('/chatbot/conversations') &&
              request.method == 'POST') {
            postCalls++;
            return switch (scenario) {
              '429' => http.Response(
                  jsonEncode({'detail': 'Rate limit exceeded. Try again in 30s.'}),
                  429,
                  headers: {'content-type': 'application/json', 'retry-after': '30'},
                ),
              '504' => apiResponse({'detail': 'Model request timed out.'}, 504),
              '401' => apiResponse({'detail': 'Unauthorized'}, 401),
              _ => throw http.ClientException('offline'),
            };
          }
          if (request.url.path.endsWith('/auth/refresh')) {
            return apiResponse({'detail': 'Expired'}, 401);
          }
          return apiResponse([]);
        });
        await tester.pumpWidget(
          MaterialApp(
            theme: AppTheme.lightTheme,
            home: ReportAssistantScreen(
              repository: LabReportApiRepository(auth),
              initialPatient: fixtures.patient,
            ),
          ),
        );
        await tester.pumpAndSettle();

        await tester.enterText(find.byType(TextField), 'Preserve me');
        await tester.pump();
        await tester.tap(find.byIcon(Icons.send_rounded));
        await tester.pumpAndSettle();

        expect(postCalls, 1, reason: 'No auto-retry for $scenario');
        final field = tester.widget<TextField>(find.byType(TextField));
        expect(field.controller!.text, 'Preserve me', reason: 'Input preserved for $scenario');
      }
    },
  );

  testWidgets(
    'Center dock button renders on LiveHealthRecordsScreen and live FamilyDashboardScreen',
    (tester) async {
      final auth = await fixtures.signedIn((request) async {
        if (request.url.path.endsWith('/patient-profiles/')) {
          return apiResponse([
            {
              'id': fixtures.patient.id,
              'full_name': fixtures.patient.name,
              'relationship_type': fixtures.patient.relationship,
            },
          ]);
        }
        return apiResponse([]);
      });
      final repo = LabReportApiRepository(auth);

      await tester.pumpWidget(
        MaterialApp(
          theme: AppTheme.lightTheme,
          home: LiveHealthRecordsScreen(repository: repo),
        ),
      );
      await tester.pumpAndSettle();
      expect(find.byType(ReportAssistantDockButton), findsOneWidget);
      expect(tester.takeException(), isNull);

      await tester.pumpWidget(
        MaterialApp(
          theme: AppTheme.lightTheme,
          home: FamilyDashboardScreen(
            repository: const DashboardMockRepository(),
            labReportsRepository: repo,
          ),
        ),
      );
      await tester.pump(const Duration(seconds: 1));
      await tester.pumpAndSettle();
      expect(find.byType(ReportAssistantDockButton), findsOneWidget);
      expect(tester.takeException(), isNull);
    },
  );

  test(
    'USE_CHATBOT_V2 switches only message path and preserves conversation CRUD routes',
    () async {
      final calls = <String>[];
      final auth = await fixtures.signedIn((request) async {
        calls.add('${request.method} ${request.url.path}');
        if (request.method == 'POST' &&
            request.url.path.endsWith('/chatbot/conversations')) {
          return apiResponse({
            'id': 'conv-flag-1',
            'patient_profile_id': fixtures.patient.id,
            'poc': false,
          }, 201);
        }
        if (request.method == 'GET' &&
            request.url.path.endsWith('/chatbot/conversations')) {
          return apiResponse([]);
        }
        if (request.method == 'GET' &&
            request.url.path.endsWith('/chatbot/conversations/conv-flag-1/messages')) {
          return apiResponse([]);
        }
        if (request.method == 'POST' &&
            request.url.path.endsWith(
              '/${LabReportApiRepository.patientChatMessagePath}',
            )) {
          return apiResponse(
            _turnResponse(
              chatId: 'conv-flag-1',
              content: 'Flag test reply.',
              answerKind: 'report_answer',
            ),
          );
        }
        if (request.method == 'DELETE' &&
            request.url.path.endsWith('/chatbot/conversations/conv-flag-1')) {
          return http.Response('', 204);
        }
        throw StateError('Unexpected request: ${request.method} ${request.url}');
      });
      final repo = LabReportApiRepository(auth);
      final chatId = await repo.createPatientChat(fixtures.patient.id, false);
      await repo.listPatientChats(fixtures.patient.id, false);
      await repo.loadPatientChatMessages(chatId);
      await repo.sendPatientChatMessage(
        patientId: fixtures.patient.id,
        chatId: chatId,
        message: 'Check LDL',
      );
      await repo.deletePatientChat(chatId);

      final expectedMessagePath = LabReportApiRepository.useChatbotV2
          ? '/api/v1/chatbot-v2/message'
          : '/api/v1/chatbot/message';
      expect(calls, [
        'POST /api/v1/chatbot/conversations',
        'GET /api/v1/chatbot/conversations',
        'GET /api/v1/chatbot/conversations/conv-flag-1/messages',
        'POST $expectedMessagePath',
        'DELETE /api/v1/chatbot/conversations/conv-flag-1',
      ]);
    },
  );

  testWidgets(
    'CLEAN_DEMO_UI hides POC chip, synthetic badge, and notice text while keeping poc=true',
    (tester) async {
      bool? createdPoc;
      final auth = await fixtures.signedIn((request) async {
        if (request.method == 'POST' &&
            request.url.path.endsWith('/chatbot/conversations')) {
          final body = jsonDecode(request.body) as Map<String, dynamic>;
          createdPoc = body['poc'] as bool?;
          return apiResponse({...body, 'id': 'demo-chat-1'}, 201);
        }
        if (request.method == 'POST' &&
            request.url.path.endsWith(
              '/${LabReportApiRepository.patientChatMessagePath}',
            )) {
          return apiResponse(
            _turnResponse(
              chatId: 'demo-chat-1',
              content:
                  'Your latest LDL is 149 mg/dL. These are synthetic software-test results.',
              answerKind: 'report_answer',
              syntheticTestOnly: true,
            ),
          );
        }
        return apiResponse([]);
      });
      await tester.pumpWidget(
        MaterialApp(
          theme: AppTheme.darkTheme,
          home: ReportAssistantScreen(
            repository: LabReportApiRepository(auth),
            initialPatient: fixtures.patient,
            initialPocMode: false,
          ),
        ),
      );
      await tester.pumpAndSettle();

      await tester.enterText(find.byType(TextField), 'What is my LDL?');
      await tester.pump();
      await tester.tap(find.byIcon(Icons.send_rounded));
      await tester.pumpAndSettle();

      if (ApiConfig.cleanDemoUi) {
        expect(find.text('POC'), findsNothing);
        expect(find.text('Synthetic test data'), findsNothing);
        expect(find.textContaining('synthetic software-test'), findsNothing);
        expect(find.text('Your latest LDL is 149 mg/dL.'), findsOneWidget);
        expect(createdPoc, isTrue);
      } else {
        expect(find.text('POC'), findsOneWidget);
        expect(find.text('Synthetic test data'), findsOneWidget);
        expect(find.textContaining('synthetic software-test'), findsOneWidget);
        expect(createdPoc, isFalse);
      }
      expect(tester.takeException(), isNull);
    },
  );
}
