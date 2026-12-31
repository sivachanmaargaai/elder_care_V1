import 'dart:convert';

import 'package:elder_care/features/family/family_connections_screen.dart';
import 'package:elder_care/features/family/family_repository.dart';
import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';

import 'live_lab_report_test.dart' as fixtures;
import 'support/auth_api_fakes.dart';

void main() {
  testWidgets('recipient verifies a code and approves only selected permissions', (tester) async {
    var status = 'pending';
    var granted = <String>[];
    Map<String, dynamic> row() => {
      'id': 'test-connection', 'outgoing': false, 'name': 'Caregiver',
      'status': status, 'requested': ['history', 'documents'], 'granted': granted,
    };
    final auth = await fixtures.signedIn((request) async {
      if (request.url.path.endsWith('/verify')) {
        expectSync(jsonDecode(request.body)['code'], 'test-code');
        status = 'review';
        return apiResponse(row());
      }
      if (request.url.path.endsWith('/decision')) {
        final body = jsonDecode(request.body);
        expectSync(body['action'], 'approve');
        granted = List<String>.from(body['permissions']);
        status = 'approved';
        return apiResponse(row());
      }
      return apiResponse([row()]);
    });
    await tester.pumpWidget(MaterialApp(home: FamilyConnectionsScreen(repository: FamilyRepository(auth))));
    await tester.pumpAndSettle();
    await tester.tap(find.text('Caregiver'));
    await tester.pumpAndSettle();
    await tester.enterText(find.byType(TextField), 'test-code');
    await tester.tap(find.text('Verify code'));
    await tester.pumpAndSettle();
    expect(tester.widget<FilledButton>(find.widgetWithText(FilledButton, 'Approve selected')).onPressed, isNull);
    await tester.tap(find.text('Medical history and readings'));
    await tester.pumpAndSettle();
    await tester.tap(find.text('Approve selected'));
    await tester.pumpAndSettle();
    expect(granted, ['history']);
    expect(find.text('Limited access'), findsOneWidget);
  });
}
