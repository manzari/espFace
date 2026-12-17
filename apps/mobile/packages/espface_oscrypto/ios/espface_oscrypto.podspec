Pod::Spec.new do |s|
  s.name             = 'espface_oscrypto'
  s.version          = '1.0.0'
  s.summary          = 'CryptoKit primitives of the espFace encrypted channel, exported as C functions.'
  s.homepage         = 'https://espface.manzari.dev'
  s.license          = { :type => 'MIT' }
  s.author           = 'manzari'
  s.source           = { :path => '.' }
  s.source_files     = 'Classes/**/*'
  s.dependency 'Flutter'
  s.platform         = :ios, '13.0'
  s.swift_version    = '5.0'
  s.pod_target_xcconfig = { 'DEFINES_MODULE' => 'YES', 'EXCLUDED_ARCHS[sdk=iphonesimulator*]' => 'i386' }
end
