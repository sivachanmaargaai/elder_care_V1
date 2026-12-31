import 'dart:convert';

import 'package:elder_care/features/auth/presentation/screens/abha_p1_screen.dart';
import 'package:elder_care/features/records/data/repositories/lab_report_api_repository.dart';
import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';

import 'live_lab_report_test.dart' as fixtures;
import 'support/auth_api_fakes.dart';

void main() {
  testWidgets('selected parent can rehearse registration and address linking', (
    tester,
  ) async {
    tester.view.physicalSize = const Size(900, 1400);
    tester.view.devicePixelRatio = 1;
    addTearDown(tester.view.reset);
    final calls = <String>[];
    final auth = await fixtures.signedIn((request) async {
      expectSync(request.url.path, contains('/${fixtures.patient.id}/abha/p1'));
      calls.add(request.url.pathSegments.last);
      if (request.url.path.endsWith('/start')) {
        final body = jsonDecode(request.body) as Map;
        expectSync(body['journey'], 'register');
        expectSync(body['consent'], true);
        return apiResponse({
          'challenge_id': 'test-challenge',
          'preview_otp': '123456',
        });
      }
      if (request.url.path.endsWith('/verify')) {
        expectSync((jsonDecode(request.body) as Map)['otp'], '123456');
        return apiResponse({
          'addresses': ['preview123@sbx', 'preview456@sbx'],
        });
      }
      if (request.url.path.endsWith('/complete')) {
        final body = jsonDecode(request.body) as Map;
        expectSync(body['address'], 'preview123@sbx');
        return apiResponse({
          'address': 'preview123@sbx',
          'preview_only': true,
          'abha_verified': false,
        });
      }
      return apiResponse({
        'preview_available': true,
        'live_available': false,
        'preview': null,
      });
    });
    await tester.pumpWidget(
      MaterialApp(
        home: AbhaP1Screen(
          patient: fixtures.patient,
          repository: LabReportApiRepository(auth),
        ),
      ),
    );
    await tester.pumpAndSettle();
    await tester.tap(find.text('Register new'));
    await tester.pumpAndSettle();
    await tester.tap(find.byType(CheckboxListTile));
    await tester.pumpAndSettle();
    await tester.tap(find.text('Generate test OTP'));
    await tester.pumpAndSettle();
    expect(find.text('Local preview code: 123456'), findsOneWidget);
    await tester.enterText(find.byType(TextField), '123456');
    await tester.pump();
    await tester.tap(find.text('Verify test OTP'));
    await tester.pumpAndSettle();
    await tester.tap(find.text('preview123@sbx'));
    await tester.pumpAndSettle();
    await tester.tap(find.text('Complete local preview'));
    await tester.pumpAndSettle();
    expect(find.text('Preview completed'), findsOneWidget);
    expect(find.text('Real ABHA verification: pending'), findsOneWidget);
    expect(calls, ['p1', 'start', 'verify', 'complete']);
  });
}
