// Stand-in declarations for GoogleTest (analyzer/treesitter_structural/clang_refine.py, 2026-12-03).
//
// Used by the clang pass only when a repository includes <gtest/gtest.h> and neither the repository nor the
// machine holds it (GoogleTest is usually a submodule or a package the checkout does not carry). Without it, every
// test file fails at its first TEST(..) and none of its calls can be bound. These declarations give the test
// macros their shape (a class per test, deriving from the fixture, with the body as its TestBody) and let the
// assertion macros evaluate their arguments. They declare nothing of GoogleTest's behaviour, and the directory is
// outside the scan root, so nothing here is ever reported as repository code.
#ifndef PVIZ_STUB_GTEST_GTEST_H_
#define PVIZ_STUB_GTEST_GTEST_H_

#include <ostream>
#include <string>

namespace testing {

class Message {
 public:
  template <typename T> Message& operator<<(const T&) { return *this; }
  Message& operator<<(std::ostream& (*)(std::ostream&)) { return *this; }
};

class AssertionResult {
 public:
  explicit operator bool() const;
  template <typename T> AssertionResult& operator<<(const T&) { return *this; }
  const char* message() const;
  const char* failure_message() const;
};
AssertionResult AssertionSuccess();
AssertionResult AssertionFailure();

class Test {
 public:
  virtual ~Test();
  static void SetUpTestSuite();
  static void TearDownTestSuite();
  static void SetUpTestCase();
  static void TearDownTestCase();
  static bool HasFatalFailure();
  static bool HasNonfatalFailure();
  static bool HasFailure();
  static bool IsSkipped();
  static void RecordProperty(const std::string& key, const std::string& value);
  static void RecordProperty(const std::string& key, long long value);

 protected:
  Test();
  virtual void SetUp();
  virtual void TearDown();

 private:
  virtual void TestBody() = 0;
};

template <typename T>
class WithParamInterface {
 public:
  typedef T ParamType;
  virtual ~WithParamInterface();
  static const ParamType& GetParam();
};

template <typename T>
class TestWithParam : public Test, public WithParamInterface<T> {};

class Environment {
 public:
  virtual ~Environment();
  virtual void SetUp();
  virtual void TearDown();
};
Environment* AddGlobalTestEnvironment(Environment* env);

class TestInfo {
 public:
  const char* name() const;
  const char* test_suite_name() const;
  const char* test_case_name() const;
};

class UnitTest {
 public:
  static UnitTest* GetInstance();
  const TestInfo* current_test_info() const;
  int random_seed() const;
};

void InitGoogleTest(int* argc, char** argv);
void InitGoogleTest();
std::string TempDir();

namespace internal {
template <typename... A> Message Check(const A&...) { return Message(); }
struct Params {
  template <typename T> operator T() const;
};
}  // namespace internal

template <typename... A> internal::Params Values(const A&...);
template <typename... A> internal::Params ValuesIn(const A&...);
template <typename... A> internal::Params Range(const A&...);
template <typename... A> internal::Params Combine(const A&...);
internal::Params Bool();

}  // namespace testing

int RUN_ALL_TESTS();

#define GTEST_TEST_CLASS_NAME_(suite, name) suite##_##name##_Test
#define TEST(suite, name)                                                            \
  class suite##_##name##_Test : public ::testing::Test { void TestBody() override; }; \
  void suite##_##name##_Test::TestBody()
#define TEST_F(fixture, name)                                                    \
  class fixture##_##name##_Test : public fixture { void TestBody() override; };  \
  void fixture##_##name##_Test::TestBody()
#define TEST_P(fixture, name)                                                    \
  class fixture##_##name##_Test : public fixture { void TestBody() override; };  \
  void fixture##_##name##_Test::TestBody()
#define FRIEND_TEST(suite, name) friend class suite##_##name##_Test
#define INSTANTIATE_TEST_SUITE_P(prefix, suite, ...) static int pviz_gtest_##prefix##_##suite##_instance = 0
#define INSTANTIATE_TEST_CASE_P(prefix, suite, ...) static int pviz_gtest_##prefix##_##suite##_instance = 0

#define PVIZ_GTEST_CHECK_(...) ::testing::internal::Check(__VA_ARGS__)
#define PVIZ_GTEST_RUN_(statement) ::testing::internal::Check(((void)(statement), 0))

#define ASSERT_TRUE(...) PVIZ_GTEST_CHECK_(__VA_ARGS__)
#define ASSERT_FALSE(...) PVIZ_GTEST_CHECK_(__VA_ARGS__)
#define ASSERT_EQ(...) PVIZ_GTEST_CHECK_(__VA_ARGS__)
#define ASSERT_NE(...) PVIZ_GTEST_CHECK_(__VA_ARGS__)
#define ASSERT_LT(...) PVIZ_GTEST_CHECK_(__VA_ARGS__)
#define ASSERT_LE(...) PVIZ_GTEST_CHECK_(__VA_ARGS__)
#define ASSERT_GT(...) PVIZ_GTEST_CHECK_(__VA_ARGS__)
#define ASSERT_GE(...) PVIZ_GTEST_CHECK_(__VA_ARGS__)
#define ASSERT_STREQ(...) PVIZ_GTEST_CHECK_(__VA_ARGS__)
#define ASSERT_STRNE(...) PVIZ_GTEST_CHECK_(__VA_ARGS__)
#define ASSERT_STRCASEEQ(...) PVIZ_GTEST_CHECK_(__VA_ARGS__)
#define ASSERT_STRCASENE(...) PVIZ_GTEST_CHECK_(__VA_ARGS__)
#define ASSERT_FLOAT_EQ(...) PVIZ_GTEST_CHECK_(__VA_ARGS__)
#define ASSERT_DOUBLE_EQ(...) PVIZ_GTEST_CHECK_(__VA_ARGS__)
#define ASSERT_NEAR(...) PVIZ_GTEST_CHECK_(__VA_ARGS__)
#define ASSERT_THAT(...) PVIZ_GTEST_CHECK_(__VA_ARGS__)
#define ASSERT_NO_FATAL_FAILURE(statement) PVIZ_GTEST_RUN_(statement)
#define ASSERT_NO_THROW(statement) PVIZ_GTEST_RUN_(statement)
#define ASSERT_ANY_THROW(statement) PVIZ_GTEST_RUN_(statement)
#define ASSERT_THROW(statement, exception) PVIZ_GTEST_RUN_(statement)
#define ASSERT_DEATH(statement, ...) PVIZ_GTEST_RUN_(statement)
#define ASSERT_DEATH_IF_SUPPORTED(statement, ...) PVIZ_GTEST_RUN_(statement)
#define ASSERT_EXIT(statement, ...) PVIZ_GTEST_RUN_(statement)

#define EXPECT_TRUE(...) PVIZ_GTEST_CHECK_(__VA_ARGS__)
#define EXPECT_FALSE(...) PVIZ_GTEST_CHECK_(__VA_ARGS__)
#define EXPECT_EQ(...) PVIZ_GTEST_CHECK_(__VA_ARGS__)
#define EXPECT_NE(...) PVIZ_GTEST_CHECK_(__VA_ARGS__)
#define EXPECT_LT(...) PVIZ_GTEST_CHECK_(__VA_ARGS__)
#define EXPECT_LE(...) PVIZ_GTEST_CHECK_(__VA_ARGS__)
#define EXPECT_GT(...) PVIZ_GTEST_CHECK_(__VA_ARGS__)
#define EXPECT_GE(...) PVIZ_GTEST_CHECK_(__VA_ARGS__)
#define EXPECT_STREQ(...) PVIZ_GTEST_CHECK_(__VA_ARGS__)
#define EXPECT_STRNE(...) PVIZ_GTEST_CHECK_(__VA_ARGS__)
#define EXPECT_STRCASEEQ(...) PVIZ_GTEST_CHECK_(__VA_ARGS__)
#define EXPECT_STRCASENE(...) PVIZ_GTEST_CHECK_(__VA_ARGS__)
#define EXPECT_FLOAT_EQ(...) PVIZ_GTEST_CHECK_(__VA_ARGS__)
#define EXPECT_DOUBLE_EQ(...) PVIZ_GTEST_CHECK_(__VA_ARGS__)
#define EXPECT_NEAR(...) PVIZ_GTEST_CHECK_(__VA_ARGS__)
#define EXPECT_THAT(...) PVIZ_GTEST_CHECK_(__VA_ARGS__)
#define EXPECT_NO_FATAL_FAILURE(statement) PVIZ_GTEST_RUN_(statement)
#define EXPECT_NO_THROW(statement) PVIZ_GTEST_RUN_(statement)
#define EXPECT_ANY_THROW(statement) PVIZ_GTEST_RUN_(statement)
#define EXPECT_THROW(statement, exception) PVIZ_GTEST_RUN_(statement)
#define EXPECT_DEATH(statement, ...) PVIZ_GTEST_RUN_(statement)
#define EXPECT_DEATH_IF_SUPPORTED(statement, ...) PVIZ_GTEST_RUN_(statement)
#define EXPECT_EXIT(statement, ...) PVIZ_GTEST_RUN_(statement)

#define SUCCEED() ::testing::Message()
#define FAIL() ::testing::Message()
#define ADD_FAILURE() ::testing::Message()
#define GTEST_SKIP() ::testing::Message()
#define GTEST_FAIL() ::testing::Message()
#define GTEST_SUCCEED() ::testing::Message()
#define SCOPED_TRACE(message) PVIZ_GTEST_CHECK_(message)

#endif  // PVIZ_STUB_GTEST_GTEST_H_
