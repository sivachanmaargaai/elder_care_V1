import 'dart:convert';

import 'package:http/http.dart' as http;
import 'package:http_parser/http_parser.dart';

import '../auth/data/repositories/auth_api_repository.dart';
import '../records/domain/entities/lab_report.dart';

const familyPermissions = {
  'overview': 'Latest health report',
  'history': 'Medical history and readings',
  'documents': 'View uploaded documents',
  'upload': 'Upload documents',
  'emergency': 'Emergency health summary',
};

class FamilyConnection {
  final String id;
  final String name;
  final bool outgoing;
  final String status;
  final Set<String> requested;
  final Set<String> granted;

  FamilyConnection(Map<String, dynamic> data)
    : id = data['id'],
      name = data['name'],
      outgoing = data['outgoing'],
      status = data['status'],
      requested = Set<String>.from(data['requested']),
      granted = Set<String>.from(data['granted']);

  bool get needsReview =>
      !outgoing && (status == 'pending' || status == 'review');
  String get label => switch (status) {
    'pending' => outgoing ? 'Awaiting approval' : 'Verify invitation code',
    'review' => 'Awaiting approval',
    'approved' =>
      granted.length < requested.length ? 'Limited access' : 'Approved',
    'declined' => 'Declined',
    'revoked' => 'Access revoked',
    'expired' => 'Expired',
    _ => 'Unavailable',
  };
}

class FamilyRepository {
  final AuthApiRepository auth;
  const FamilyRepository(this.auth);

  Future<http.Response> _send(
    String path, {
    Map<String, dynamic>? body,
    LabDocument? file,
  }) async {
    final response = await auth.sendAuthenticated((base, token) {
      final uri = base.resolve('family-connections$path');
      final http.BaseRequest request;
      if (file != null) {
        request = http.MultipartRequest('POST', uri)
          ..files.add(
            http.MultipartFile.fromBytes(
              'file',
              file.bytes,
              filename: file.name,
              contentType: MediaType.parse(file.mimeType),
            ),
          );
      } else {
        final jsonRequest = http.Request(body == null ? 'GET' : 'POST', uri);
        if (body != null) {
          jsonRequest.headers['Content-Type'] = 'application/json';
          jsonRequest.body = jsonEncode(body);
        }
        request = jsonRequest;
      }
      request.headers['Authorization'] = 'Bearer $token';
      return request;
    });
    if (response.statusCode < 200 || response.statusCode >= 300) {
      final retryAfter = int.tryParse(response.headers['retry-after'] ?? '');
      Object? data;
      try {
        data = response.bodyBytes.isEmpty
            ? null
            : jsonDecode(utf8.decode(response.bodyBytes));
      } on FormatException {
        data = null;
      }
      final detail = data is Map ? data['detail'] : null;
      throw Exception(
        detail is String && detail.trim().isNotEmpty
            ? detail.trim()
            : response.statusCode == 429 && retryAfter != null
            ? 'Too many requests. Please wait $retryAfter seconds and try again.'
            : response.statusCode == 429
            ? 'Too many requests. Please wait a moment and try again.'
            : 'Request failed (HTTP ${response.statusCode}). Check the details and try again.',
      );
    }
    return response;
  }

  Future<List<FamilyConnection>> list() async {
    final rows = jsonDecode((await _send('')).body) as List;
    return rows
        .map((row) => FamilyConnection(row as Map<String, dynamic>))
        .toList();
  }

  Future<Map<String, dynamic>> invite(
    String phone,
    Set<String> permissions,
  ) async => jsonDecode(
    (await _send(
      '',
      body: {'phone': phone, 'permissions': permissions.toList()},
    )).body,
  );

  Future<FamilyConnection> verify(String id, String code) async =>
      FamilyConnection(
        jsonDecode((await _send('/$id/verify', body: {'code': code})).body),
      );

  Future<void> decide(String id, String action, Set<String> permissions) async {
    await _send(
      '/$id/decision',
      body: {'action': action, 'permissions': permissions.toList()},
    );
  }

  Future<Map<String, dynamic>> shared(String id, String scope) async =>
      jsonDecode((await _send('/$id/shared/$scope')).body);

  Future<LabDocument> document(String id, String reportId) async {
    final response = await _send('/$id/documents/$reportId');
    final mime = response.headers['content-type']?.split(';').first;
    final extension = switch (mime) {
      'application/pdf' => 'pdf',
      'image/jpeg' => 'jpg',
      'image/png' => 'png',
      _ => throw const FormatException('Unsupported document type.'),
    };
    return LabDocument(
      name: 'Shared document.$extension',
      bytes: response.bodyBytes,
    );
  }

  Future<void> upload(String id, LabDocument document) async {
    await _send('/$id/documents', file: document);
  }
}
