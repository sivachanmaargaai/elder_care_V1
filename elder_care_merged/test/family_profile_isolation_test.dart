import 'dart:convert';

import 'package:elder_care/features/auth/presentation/screens/account_screen.dart';
import 'package:elder_care/features/onboarding/domain/family_setup.dart';
import 'package:elder_care/features/records/data/repositories/lab_report_api_repository.dart';
import 'package:elder_care/features/records/domain/entities/lab_report.dart';
import 'package:elder_care/features/records/presentation/screens/live_health_records_screen.dart';
import 'package:elder_care/features/records/presentation/screens/report_assistant_screen.dart';
import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:http/http.dart' as http;

import 'live_lab_report_test.dart' as fixtures;
import 'support/auth_api_fakes.dart';

const father = PatientChoice(id: 'father-id', name: 'Test Father', relationship: 'father');
const mother = PatientChoice(id: 'mother-id', name: 'Test Mother', relationship: 'mother');

Map<String, dynamic> profile(PatientChoice patient) => {
  'id': patient.id, 'full_name': patient.name,
  'relationship_type': patient.relationship,
};

void main() {
  testWidgets('profile UI edits selected parent and confirms deletion', (tester) async {
    tester.view.physicalSize = const Size(900, 1600);
    tester.view.devicePixelRatio = 1;
    addTearDown(tester.view.reset);
    final profiles = [
      {...profile(father), 'date_of_birth': '1960-01-01', 'gender': 'male'},
      {...profile(mother), 'date_of_birth': '1962-01-01', 'gender': 'female'},
    ];
    var deletes = 0;
    final auth = await fixtures.signedIn((request) async {
      if (request.method == 'PATCH') {
        expectSync(request.url.path, endsWith(father.id));
        profiles[0] = {...profiles[0], ...jsonDecode(request.body) as Map<String, dynamic>};
        return apiResponse(profiles[0]);
      }
      if (request.method == 'DELETE') {
        expectSync(request.url.path, endsWith(father.id));
        deletes++;
        profiles.removeAt(0);
        return http.Response('', 204);
      }
      return apiResponse(profiles);
    });
    final repo = LabReportApiRepository(auth);
    await tester.pumpWidget(MaterialApp(home: AccountScreen(
      repository: auth, profilesRepository: repo, demoSetup: FamilySetupStore(),
    )));
    await tester.pumpAndSettle();
    await tester.tap(find.text('Edit'));
    await tester.pumpAndSettle();
    expect(find.text('Edit family profile'), findsOneWidget);
    await tester.enterText(find.byType(TextFormField).first, 'Edited Father');
    await tester.ensureVisible(find.text('Review & Save Profile'));
    await tester.tap(find.text('Review & Save Profile'));
    await tester.pumpAndSettle();
    await tester.tap(find.text('Confirm'));
    await tester.pumpAndSettle();
    expect(profiles[0]['full_name'], 'Edited Father');
    expect(find.text('Edit'), findsOneWidget);
    await tester.tap(find.byTooltip('Delete profile'));
    await tester.pumpAndSettle();
    await tester.tap(find.text('Cancel'));
    await tester.pumpAndSettle();
    expect(deletes, 0);
    await tester.tap(find.byTooltip('Delete profile'));
    await tester.pumpAndSettle();
    await tester.tap(find.widgetWithText(FilledButton, 'Delete profile'));
    await tester.pumpAndSettle();
    expect(deletes, 1);
    expect(profiles.single['id'], mother.id);
    expect(tester.takeException(), isNull);
  });

  test('create, edit and delete invalidate profile cache and retain selected UUID', () async {
    final profiles = [profile(father)];
    final auth = await fixtures.signedIn((request) async {
      if (request.method == 'POST') {
        profiles.add(profile(mother));
        return apiResponse(profile(mother), 201);
      }
      if (request.method == 'PATCH') {
        expect(request.url.path, endsWith(mother.id));
        final data = {...profiles.last, ...jsonDecode(request.body) as Map<String, dynamic>};
        profiles[1] = data;
        return apiResponse(data);
      }
      if (request.method == 'DELETE') {
        expect(request.url.path, endsWith(mother.id));
        profiles.removeLast();
        return http.Response('', 204);
      }
      return apiResponse(profiles);
    });
    final repo = LabReportApiRepository(auth);
    expect((await repo.fetchPatients()).single.id, father.id);
    expect((await repo.createPatientProfile({'full_name': mother.name})).id, mother.id);
    expect(repo.activePatientId.value, mother.id);
    expect(await repo.fetchPatients(), hasLength(2));
    final edited = await repo.updatePatientProfile(mother.id, {'full_name': 'Edited Mother'});
    expect(edited.id, mother.id);
    expect((await repo.fetchPatients()).last.name, 'Edited Mother');
    await repo.deletePatientProfile(mother.id);
    expect(repo.activePatientId.value, isNull);
    expect((await repo.fetchPatients()).single.id, father.id);
  });

  testWidgets('switching profile loads only the selected report list', (tester) async {
    tester.view.physicalSize = const Size(900, 1600);
    tester.view.devicePixelRatio = 1;
    addTearDown(tester.view.reset);
    final requestedPatients = <String?>[];
    final auth = await fixtures.signedIn((request) async {
      if (request.url.path.endsWith('/patient-profiles/')) {
        return apiResponse([profile(father), profile(mother)]);
      }
      final id = request.url.queryParameters['patient_profile_id'];
      requestedPatients.add(id);
      expectSync(id, anyOf(father.id, mother.id));
      return apiResponse([{
        'id': 'report-$id',
        'patient_profile_id': id,
        'original_filename': 'synthetic.pdf',
        'mime_type': 'application/pdf',
        'created_at': '2026-12-04T05:00:00Z',
        'report_name': id == father.id ? 'Father panel' : 'Mother panel',
        'report_type': 'blood',
        'report_date': '2026-12-04',
      }]);
    });
    final repo = LabReportApiRepository(auth);
    await tester.pumpWidget(MaterialApp(home: LiveHealthRecordsScreen(repository: repo)));
    await tester.pumpAndSettle();
    expect(find.text('Father panel'), findsOneWidget);
    repo.selectPatient(mother.id);
    for (var i = 0; i < 20 && find.text('Mother panel').evaluate().isEmpty; i++) {
      await tester.pump(const Duration(milliseconds: 100));
    }
    expect(requestedPatients, contains(mother.id));
    expect(find.text('Mother panel'), findsOneWidget,
      reason: tester.widgetList<Text>(find.byType(Text)).map((text) => text.data).join(' | '));
    expect(find.text('Father panel'), findsNothing);
    repo.selectPatient(father.id);
    for (var i = 0; i < 20 && find.text('Father panel').evaluate().isEmpty; i++) {
      await tester.pump(const Duration(milliseconds: 100));
    }
    expect(find.text('Father panel'), findsOneWidget);
    expect(find.text('Mother panel'), findsNothing);
    expect(tester.takeException(), isNull);
  });

  testWidgets('reopening starts fresh and only explicit history shows saved chats', (tester) async {
    final historyRequests = <String>[];
    final auth = await fixtures.signedIn((request) async {
      historyRequests.add(request.url.path);
      if (request.url.path.endsWith('/chatbot/conversations')) {
        final patient = request.url.queryParameters['patient_profile_id'];
        if (patient == null) throw StateError('Missing patient filter');
        return apiResponse([{
          'id': 'chat-$patient', 'patient_profile_id': patient,
          'poc': true, 'title': 'Saved chat', 'turn_count': 1,
          'updated_at': '2026-12-04T05:00:00Z',
        }]);
      }
      final id = request.url.pathSegments[request.url.pathSegments.length - 2];
      return apiResponse([
        {'conversation_id': id, 'role': 'user', 'content': 'Question'},
        {'conversation_id': id, 'role': 'assistant',
          'content': id == 'chat-father-id' ? 'Father saved answer' : 'Mother saved answer'},
      ]);
    });
    final repo = LabReportApiRepository(auth);
    Widget screen(PatientChoice patient, String key) => MaterialApp(
      home: ReportAssistantScreen(key: ValueKey(key), repository: repo,
        initialPatient: patient, patients: const [father, mother], initialPocMode: true),
    );
    for (final patient in [father, mother, father]) {
      historyRequests.clear();
      await tester.pumpWidget(screen(patient, patient.id));
      await tester.pumpAndSettle();
      expect(historyRequests, isEmpty);
      expect(find.text('Father saved answer'), findsNothing);
      expect(find.text('Mother saved answer'), findsNothing);

      await tester.tap(find.byTooltip('Saved chats'));
      await tester.pumpAndSettle();
      expect(historyRequests, hasLength(1));
      await tester.tap(find.text('Saved chat'));
      await tester.pumpAndSettle();
      expect(historyRequests.last, endsWith('/chat-${patient.id}/messages'));
      expect(find.text('Father saved answer'), patient == father ? findsOneWidget : findsNothing);
      expect(find.text('Mother saved answer'), patient == mother ? findsOneWidget : findsNothing);
    }
    expect(tester.takeException(), isNull);
  });
}
