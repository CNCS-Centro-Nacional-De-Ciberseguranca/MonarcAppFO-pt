<?php declare(strict_types=1);

namespace MonarcAppFo\Tests\Unit\Validator\InputValidator\Recommendation;

use Monarc\Core\Service\ConnectedUserService;
use Monarc\Core\Table\Interfaces\UniqueCodeTableInterface;
use Monarc\Core\Validator\InputValidator\InputValidationTranslator;
use Monarc\FrontOffice\Validator\InputValidator\Recommendation\PatchRecommendationDataInputValidator;
use MonarcAppFo\Tests\Unit\AbstractUnitTestCase;
use PHPUnit\Framework\MockObject\MockObject;

/**
 * The "measures" rule tells the services three different things, and telling them apart matters:
 * an absent field must leave the recommendation's controls alone, an empty list must unlink them
 * all. They were indistinguishable while the rule was an ArrayInput, which normalises an absent
 * field to an empty array -- every request that omitted the field then wiped the links.
 */
class LinkedMeasuresRuleTest extends AbstractUnitTestCase
{
    private const A_MEASURE_UUID = '2384f380-98ff-5e7c-88a4-19b9fc6437f9';
    private const ANOTHER_MEASURE_UUID = '823a4e2b-0d8f-566c-b888-dd1b532d5439';

    private PatchRecommendationDataInputValidator $validator;

    /** @var UniqueCodeTableInterface|MockObject */
    private $recommendationTable;

    public function setUp(): void
    {
        parent::setUp();

        $connectedUserService = $this->createMock(ConnectedUserService::class);
        $connectedUserService->method('getConnectedUser')->willReturn(null);
        $this->recommendationTable = $this->createMock(UniqueCodeTableInterface::class);
        $this->recommendationTable->method('doesCodeAlreadyExist')->willReturn(false);

        $this->validator = new PatchRecommendationDataInputValidator(
            [],
            new InputValidationTranslator($connectedUserService, []),
            $this->recommendationTable
        );
    }

    public function testTheControlsAreLeftAloneWhenTheFieldIsAbsent(): void
    {
        static::assertTrue($this->validator->isValid($this->recommendationData()));

        /* isset() is what the services branch on, and it has to be false here. */
        static::assertFalse(isset($this->validator->getValidData()['measures']));
    }

    public function testTheControlsAreLeftAloneWhenTheFieldIsNull(): void
    {
        static::assertTrue($this->validator->isValid($this->recommendationData(['measures' => null])));

        static::assertFalse(isset($this->validator->getValidData()['measures']));
    }

    public function testAnEmptyListUnlinksThemAll(): void
    {
        static::assertTrue($this->validator->isValid($this->recommendationData(['measures' => []])));

        $validData = $this->validator->getValidData();
        static::assertTrue(isset($validData['measures']));
        static::assertSame([], $validData['measures']);
    }

    public function testTheListedUuidsArePassedThrough(): void
    {
        $uuids = [self::A_MEASURE_UUID, self::ANOTHER_MEASURE_UUID];

        static::assertTrue($this->validator->isValid($this->recommendationData(['measures' => $uuids])));

        static::assertSame($uuids, $this->validator->getValidData()['measures']);
    }

    /**
     * @dataProvider invalidMeasuresProvider
     */
    public function testTheValueIsRejectedWhenItIsNotAListOfUuids($measures): void
    {
        static::assertFalse($this->validator->isValid($this->recommendationData(['measures' => $measures])));
        static::assertArrayHasKey('measures', $this->validator->getErrorMessages());
    }

    public function invalidMeasuresProvider(): array
    {
        return [
            'not a list' => [self::A_MEASURE_UUID],
            'too short an element' => [['abc']],
            'an element that is not a string' => [[123]],
            'a list with one bad element' => [[self::A_MEASURE_UUID, 'abc']],
        ];
    }

    private function recommendationData(array $extraData = []): array
    {
        return array_merge([
            'code' => 'GR.CO-5',
            'description' => 'A recommendation.',
            'importance' => 2,
        ], $extraData);
    }
}
